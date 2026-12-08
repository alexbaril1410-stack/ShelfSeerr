"""Audible marketplace metadata provider for audiobook catalogue searches.

The public catalogue endpoint is unofficial and may change without notice. No
Audible account credentials are required for public catalogue searches.
"""

import re
from contextlib import suppress
from datetime import UTC, date, datetime
from html import unescape
from html.parser import HTMLParser
from typing import Any
from urllib.parse import quote

import requests

from shelfmark.core.cache import cacheable
from shelfmark.core.config import config as app_config
from shelfmark.core.logger import setup_logger
from shelfmark.core.settings_registry import (
    ActionButton,
    CheckboxField,
    HeadingField,
    SelectField,
    SettingsField,
    register_settings,
)
from shelfmark.metadata_providers import (
    BookMetadata,
    DisplayField,
    MetadataProvider,
    MetadataSearchOptions,
    SearchResult,
    SearchType,
    SortOrder,
    TextSearchField,
    register_provider,
    register_provider_kwargs,
)

logger = setup_logger(__name__)

_AUDIBLE_MARKETPLACES = [
    {"value": "fr", "label": "France (audible.fr)"},
    {"value": "com", "label": "États-Unis (audible.com)"},
    {"value": "co.uk", "label": "Royaume-Uni (audible.co.uk)"},
    {"value": "de", "label": "Allemagne (audible.de)"},
    {"value": "ca", "label": "Canada (audible.ca)"},
    {"value": "es", "label": "Espagne (audible.es)"},
    {"value": "it", "label": "Italie (audible.it)"},
    {"value": "com.au", "label": "Australie (audible.com.au)"},
]
_RESPONSE_GROUPS = "contributors,product_desc,product_attrs,product_extended_attrs,media,rating,series,category_ladders,product_details"
_TIMEOUT_SECONDS = 20
_MAX_RESULTS = 50


def _text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, dict):
        value = value.get("name") or value.get("value") or value.get("display_name")
    result = " ".join(str(value).split())
    return result or None


class _DescriptionParser(HTMLParser):
    """Convert Audible HTML descriptions to readable plain text."""

    _BLOCK_TAGS = frozenset({"p", "div", "br", "li", "ul", "ol", "h1", "h2", "h3"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in self._BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in self._BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def _clean_description(value: Any) -> str | None:
    raw = _text(value)
    if not raw:
        return None
    parser = _DescriptionParser()
    with suppress(Exception):
        parser.feed(unescape(raw))
        parser.close()
        cleaned = "".join(parser.parts)
        lines = [" ".join(line.split()) for line in cleaned.splitlines()]
        result = "\n".join(line for line in lines if line)
        return result or None
    return " ".join(raw.split())


def _names(value: Any) -> list[str]:
    if isinstance(value, (dict, str)):
        value = [value]
    if not isinstance(value, list):
        return []
    names = []
    for item in value:
        # Some Audible.fr responses put the author and translator in one
        # display string instead of returning separate contributor roles:
        # "Lisa Jewell, Cécile Arbus - traducteur".
        if isinstance(item, dict):
            role = str(item.get("role") or item.get("role_name") or "").strip().casefold()
            if any(term in role for term in ("translat", "traduct", "adaptat", "übersetz")):
                continue
        name = _text(item)
        if not name:
            continue
        translator_label = (
            r"(?:traduct\w*|translat\w*|adaptat\w*|übersetz\w*|"
            r"traductor\w*|traducción|traduzione|tradutor\w*)"
        )
        # Audible uses several localized forms, including "traduction" and
        # "translation", and may append them to a combined author string.
        name = re.split(
            rf"\s*(?:,|;|\|)\s*[^,;|]+?\s*[-–(]\s*{translator_label}\b.*$",
            name,
            maxsplit=1,
            flags=re.IGNORECASE,
        )[0].strip()
        # If this item is itself a translator entry, discard the whole name.
        if re.search(
            rf"\s*[-–(]\s*{translator_label}\b",
            name,
            flags=re.IGNORECASE,
        ):
            continue
        if name and name not in names:
            names.append(name)
    return names


def _contributors(product: dict[str, Any]) -> tuple[list[str], list[str]]:
    authors: list[str] = []
    narrators: list[str] = []
    raw = product.get("contributors")
    if isinstance(raw, dict):
        authors = _names(raw.get("authors") or raw.get("author"))
        narrators = _names(raw.get("narrators") or raw.get("narrator"))
    elif isinstance(raw, list):
        for entry in raw:
            if not isinstance(entry, dict):
                continue
            role = str(entry.get("role") or entry.get("role_name") or "").strip().casefold()
            name = _text(entry)
            if not name:
                continue

            # Audible.fr may localize contributor roles. Only explicit author
            # roles belong in the author list; translators must never be used
            # as a fallback author.
            if any(
                term in role
                for term in ("translat", "traduct", "adaptat", "übersetz", "traducc", "traduz")
            ):
                continue
            if any(term in role for term in ("author", "auteur", "autor")):
                # Author-role entries can still contain a combined display
                # value such as "Matt Dinniman, Chloé Atangana - traducteur".
                # Always run them through the same name cleaner as other
                # Audible author fields before exposing them to the UI.
                for author in _names(name):
                    if author not in authors:
                        authors.append(author)
            if (
                any(term in role for term in ("narrat", "sprecher", "lecteur"))
                and name not in narrators
            ):
                narrators.append(name)

    # Untyped product-level fields are only safe when Audible returned no
    # contributor list. Never promote an unrecognized contributor to author.
    if raw is None:
        if not authors:
            authors = _names(product.get("authors") or product.get("author"))
        if not narrators:
            narrators = _names(product.get("narrators") or product.get("narrator"))
    return authors, narrators


def _series_fields(
    product: dict[str, Any],
    product_title: str | None = None,
) -> tuple[str | None, str | None, float | None]:
    """Extract the most relevant Audible series, preferring the actual book series.

    Audible can attach a broad franchise/collection (for example, Wizarding World)
    alongside the proper numbered series (Harry Potter). Prefer a series whose name
    appears in the product title; otherwise preserve the provider's original order.
    """
    candidates: list[Any] = [
        product.get("series"),
        product.get("series_list"),
        product.get("series_info"),
        product.get("featured_series"),
        product.get("product_extended_attrs"),
    ]
    relationships = product.get("relationships")
    if isinstance(relationships, dict):
        candidates.extend([relationships.get("series"), relationships.get("series_list")])

    parsed: list[tuple[str | None, str | None, float | None]] = []
    for raw in candidates:
        if isinstance(raw, dict):
            nested = raw.get("series")
            if isinstance(nested, dict):
                entry = dict(raw)
                entry.update(nested)
            else:
                entry = raw
            entries = [entry]
        elif isinstance(raw, list):
            entries = [item for item in raw if isinstance(item, dict)]
        else:
            continue

        for entry in entries:
            nested_series = entry.get("series")
            series = nested_series if isinstance(nested_series, dict) else entry
            series_id = _text(series.get("asin") or series.get("id") or series.get("series_id"))
            series_name = _text(
                series.get("title") or series.get("name") or series.get("series_title")
            )
            raw_position = (
                entry.get("sequence")
                or entry.get("position")
                or entry.get("sequence_number")
                or series.get("sequence")
                or series.get("position")
                or series.get("sequence_number")
            )
            position = None
            with suppress(TypeError, ValueError):
                position = float(str(raw_position).replace(",", "."))
            if (series_name or series_id) and (series_id, series_name, position) not in parsed:
                parsed.append((series_id, series_name, position))

    if not parsed:
        return None, None, None

    normalized_title = " ".join((product_title or "").casefold().split())
    if normalized_title:
        matching = [
            item
            for item in parsed
            if item[1] and " ".join(item[1].casefold().split()) in normalized_title
        ]
        if matching:
            # When several names match, use the most specific (longest) one.
            return max(matching, key=lambda item: len(item[1] or ""))

    return parsed[0]


class _ChartASINParser(HTMLParser):
    """Extract Audible product ASINs from chart markup, preserving chart order."""

    _ASIN_PATTERN = re.compile(r"/pd/([A-Z0-9]{10})(?:[/?#]|$)", re.IGNORECASE)

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.asins: list[str] = []
        self._seen: set[str] = set()

    def _add(self, value: str | None) -> None:
        if not value:
            return
        candidates = [value.strip()]
        candidates.extend(match.group(1) for match in self._ASIN_PATTERN.finditer(value))
        for candidate in candidates:
            asin = candidate.upper()
            if re.fullmatch(r"[A-Z0-9]{10}", asin) and asin not in self._seen:
                self._seen.add(asin)
                self.asins.append(asin)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        for key in ("data-asin", "data-product-id", "data-item-id"):
            self._add(values.get(key))
        self._add(values.get("href"))

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)


def _product_items(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, dict):
        return []
    for key in ("items", "products", "product_list"):
        items = payload.get(key)
        if isinstance(items, list):
            return [item for item in items if isinstance(item, dict)]
    nested = payload.get("response")
    if isinstance(nested, dict):
        return _product_items(nested)
    return []


def _cover_url(product: dict[str, Any]) -> str | None:
    images = product.get("product_images") or product.get("images") or {}
    if isinstance(images, dict):
        for key in ("500", "large", "high", "medium"):
            value = images.get(key)
            if isinstance(value, str) and value:
                return value
        for value in images.values():
            if isinstance(value, str) and value:
                return value
    elif isinstance(images, list):
        for image in images:
            if isinstance(image, dict):
                url = image.get("url") or image.get("image_url")
                if url:
                    return str(url)
    return None


def _duration(product: dict[str, Any]) -> str | None:
    raw = product.get("runtime_length_min") or product.get("runtime_length")
    if raw is None:
        return None
    with suppress(TypeError, ValueError):
        minutes = int(float(raw))
        if minutes > 0:
            hours, remainder = divmod(minutes, 60)
            if hours and remainder:
                return f"{hours} h {remainder} min"
            if hours:
                return f"{hours} h"
            return f"{remainder} min"
    return None


def _release_date(product: dict[str, Any]) -> date | None:
    """Return Audible's exact release date when it is available."""
    raw = product.get("release_date") or product.get("publication_date")
    if not raw:
        return None
    with suppress(TypeError, ValueError, OverflowError):
        if isinstance(raw, (int, float)):
            return datetime.fromtimestamp(raw, UTC).date()
        value = str(raw).strip()
        return date.fromisoformat(value[:10])
    return None


def _year(product: dict[str, Any]) -> int | None:
    raw = product.get("release_date") or product.get("publication_date")
    if not raw:
        return None
    with suppress(TypeError, ValueError):
        if isinstance(raw, (int, float)):
            return datetime.fromtimestamp(raw, UTC).year
        return int(str(raw)[:4])
    return None


def _language(product: dict[str, Any]) -> str | None:
    attrs = product.get("language") or product.get("language_code")
    if isinstance(attrs, dict):
        return _text(attrs.get("display_name") or attrs.get("name") or attrs.get("code"))
    return _text(attrs)


def _is_french_language(language: str | None) -> bool:
    if not language:
        return False
    normalized = language.strip().lower().replace("_", "-")
    return normalized in {
        "fr",
        "fre",
        "fra",
        "french",
        "français",
        "francais",
    } or normalized.startswith("fr-")


def _parse_product(product: dict[str, Any], marketplace: str) -> BookMetadata | None:
    asin = _text(product.get("asin") or product.get("product_id"))
    title = _text(product.get("title") or product.get("short_title"))
    if not asin or not title:
        return None

    authors, narrators = _contributors(product)
    publisher = _text(product.get("publisher_name") or product.get("publisher"))
    description = _clean_description(
        product.get("publisher_summary")
        or product.get("merchandising_summary")
        or product.get("product_description")
        or product.get("description")
    )
    series_id, series_name, series_position = _series_fields(product, title)
    genres = _names(product.get("category_ladders") or product.get("categories"))
    rating = product.get("rating") or {}
    rating_value = None
    if isinstance(rating, dict):
        rating_value = (
            rating.get("average_rating")
            or rating.get("display_stars")
            or rating.get("overall_distribution")
        )
        if isinstance(rating_value, dict):
            rating_value = rating_value.get("display_stars") or rating_value.get("average_rating")
    else:
        rating_value = rating

    display_fields: list[DisplayField] = []
    duration = _duration(product)
    if duration:
        display_fields.append(DisplayField(label="Durée", value=duration, icon="clock"))
    if narrators:
        display_fields.append(
            DisplayField(label="Narrateur", value=", ".join(narrators), icon="mic")
        )
    if rating_value is not None:
        display_fields.append(
            DisplayField(label="Note Audible", value=str(rating_value), icon="star")
        )

    return BookMetadata(
        provider="audible",
        provider_id=asin,
        title=title,
        provider_display_name="Audible",
        authors=authors,
        narrators=narrators,
        cover_url=_cover_url(product),
        description=description,
        publisher=publisher,
        publish_year=_year(product),
        language=_language(product),
        genres=genres,
        source_url=f"https://www.audible.{marketplace}/pd/{quote(asin)}",
        cover_aspect="square",
        display_fields=display_fields,
        series_id=series_id,
        series_name=series_name,
        series_position=series_position,
    )


@register_provider("audible")
class AudibleProvider(MetadataProvider):
    """Search public Audible audiobook catalogues."""

    name = "audible"
    display_name = "Audible"
    requires_auth = False
    supported_sorts = (
        SortOrder.TRENDING,
        SortOrder.POPULARITY,
        SortOrder.RATING,
        SortOrder.NEWEST,
        SortOrder.OLDEST,
    )
    capabilities = ()
    search_fields = (
        TextSearchField(
            key="narrator",
            label="Narrateur",
            placeholder="Rechercher un narrateur...",
            description="Filtrer les livres audio par narrateur",
        ),
        TextSearchField(
            key="series",
            label="Série",
            placeholder="Rechercher une série Audible...",
            description="Afficher les livres audio appartenant à une série",
            suggestions_endpoint="/api/metadata/field-options?provider=audible&field=series",
        ),
    )

    def __init__(self, marketplace: str = "fr", french_only: bool = False) -> None:
        self.marketplace = (
            marketplace
            if marketplace in {item["value"] for item in _AUDIBLE_MARKETPLACES}
            else "fr"
        )
        self.french_only = bool(french_only)
        self.base_url = f"https://api.audible.{self.marketplace}/1.0"

    def is_available(self) -> bool:
        return True

    def _request(self, path: str, params: dict[str, Any]) -> dict[str, Any] | None:
        try:
            response = requests.get(
                f"{self.base_url}/{path.lstrip('/')}",
                params=params,
                headers={
                    "Accept": "application/json",
                    "User-Agent": "ShelfSeerr/1.0 (audiobook metadata search)",
                },
                timeout=_TIMEOUT_SECONDS,
            )
            response.raise_for_status()
            payload = response.json()
            return payload if isinstance(payload, dict) else None
        except requests.HTTPError as exc:
            response = exc.response
            detail = ""
            if response is not None:
                with suppress(Exception):
                    detail = response.text[:1000].strip()
            logger.warning(
                "Audible catalogue request failed (%s) [%s] %s: %s",
                self.marketplace,
                response.status_code if response is not None else "HTTP",
                exc,
                detail or "no response body",
            )
            return None
        except (requests.RequestException, ValueError) as exc:
            logger.warning("Audible catalogue request failed (%s): %s", self.marketplace, exc)
            return None

    def _search_once(self, query: str, options: MetadataSearchOptions) -> dict[str, Any] | None:
        """Search Audible's JSON catalogue directly, as ReadMeABook does."""
        page_size = min(max(options.limit, 1), _MAX_RESULTS)
        params: dict[str, Any] = {
            "keywords": query,
            "num_results": page_size,
            "page": max(options.page - 1, 0),
            "response_groups": _RESPONSE_GROUPS,
        }
        if options.sort == SortOrder.POPULARITY:
            params["products_sort_by"] = "BestSellers"
        elif options.sort == SortOrder.RATING:
            params["products_sort_by"] = "AvgRating"
        elif options.sort == SortOrder.NEWEST:
            params["products_sort_by"] = "-ReleaseDate"
        elif options.sort == SortOrder.OLDEST:
            params["products_sort_by"] = "ReleaseDate"
        if options.search_type == SearchType.AUTHOR:
            params.pop("keywords")
            params["author"] = query
        elif options.search_type == SearchType.TITLE:
            params.pop("keywords")
            params["title"] = query

        narrator = str(options.fields.get("narrator", "")).strip()
        if narrator:
            params["narrator"] = narrator

        payload = self._request("catalog/products", params)
        return payload if payload and _product_items(payload) else None

    def discover(
        self,
        section: str,
        *,
        limit: int = 20,
        page: int = 1,
        user_id: int | None = None,
    ) -> SearchResult:
        """Load a cached page of Audible's native popularity/bestseller charts."""
        return self._discover_cached(
            self.marketplace, self.french_only, section, max(1, min(limit, 40)), max(1, page)
        )

    @cacheable(ttl_key="METADATA_CACHE_SEARCH_TTL", ttl_default=300, key_prefix="audible:charts:v1")
    def _discover_cached(
        self,
        marketplace: str,
        french_only: bool,
        section: str,
        limit: int,
        page: int,
    ) -> SearchResult:
        """Cache chart pages by marketplace and language-filter configuration."""
        return self._discover_uncached(marketplace, french_only, section, limit, page)

    def _discover_uncached(
        self,
        marketplace: str,
        french_only: bool,
        section: str,
        safe_limit: int,
        safe_page: int,
    ) -> SearchResult:
        """Fetch one page of Audible's native French popularity/bestseller charts."""
        chart_paths = {
            "popular": "/charts?scoringSystem=popular&searchLanguage=french",
            "trending": "/charts/best?scoringSystem=bestSeller&searchLanguage=french",
        }
        chart_path = chart_paths.get(section)
        if not chart_path:
            return SearchResult(books=[], page=safe_page, total_found=0, has_more=False)

        chart_url = f"https://www.audible.{marketplace}{chart_path}"
        try:
            response = requests.get(
                chart_url,
                params={"page": safe_page, "pageSize": safe_limit},
                headers={
                    "Accept": "text/html",
                    "User-Agent": "Mozilla/5.0 (compatible; ShelfSeerr/1.0; audiobook discovery)",
                },
                timeout=_TIMEOUT_SECONDS,
            )
            response.raise_for_status()
            parser = _ChartASINParser()
            parser.feed(response.text)
            parser.close()
        except (requests.RequestException, ValueError) as exc:
            logger.warning("Audible %s chart request failed (%s): %s", section, marketplace, exc)
            return SearchResult(books=[], page=safe_page, total_found=0, has_more=False)

        # The same first 20 ASINs are used by the homepage shelf and the Tendances
        # search result. Subsequent requests ask Audible for the next chart page.
        asins = parser.asins[:safe_limit]
        if not asins:
            return SearchResult(books=[], page=safe_page, total_found=0, has_more=False)

        payload = self._request(
            "catalog/products",
            {
                "asins": ",".join(asins),
                "num_results": len(asins),
                "response_groups": _RESPONSE_GROUPS,
            },
        )
        products_by_asin = {
            str(product.get("asin") or "").upper(): product for product in _product_items(payload)
        }
        books: list[BookMetadata] = []
        for asin in asins:
            product = products_by_asin.get(asin.upper())
            if not product:
                continue
            book = _parse_product(product, marketplace)
            if not book:
                continue
            if french_only and not _is_french_language(book.language):
                continue
            books.append(book)

        # Chart endpoints do not expose a dependable total count. A full page
        # indicates that the infinite-scroll client can request another page.
        return SearchResult(
            books=books,
            page=safe_page,
            total_found=0,
            has_more=len(asins) >= safe_limit,
        )

    def _search_payload(self, options: MetadataSearchOptions) -> dict[str, Any] | None:
        """Run one direct Audible catalogue search; no speculative spelling retries."""
        query = options.query.strip()
        if not query:
            return None
        # Audible's catalogue wildcard returns the full searchable catalogue.
        return self._search_once(query, options)

    def get_search_field_options(
        self, field_key: str, query: str | None = None
    ) -> list[dict[str, str]]:
        """Return cached Audible series suggestions."""
        normalized_query = (query or "").strip()
        if field_key != "series" or len(normalized_query) < 2:
            return []
        return self._series_options_cached(self.marketplace, normalized_query)

    @cacheable(ttl=120, key_prefix="audible:series:options:v1")
    def _series_options_cached(self, marketplace: str, query: str) -> list[dict[str, str]]:
        """Cache series typeahead by marketplace and normalized query."""
        payload = self._request(
            "catalog/products",
            {
                "keywords": query,
                "num_results": 50,
                "response_groups": "series,product_attrs",
            },
        )
        options: list[dict[str, str]] = []
        seen: set[str] = set()
        for product in _product_items(payload):
            raw_series = product.get("series")
            if isinstance(raw_series, dict):
                raw_series = [raw_series]
            if not isinstance(raw_series, list):
                continue
            for series in raw_series:
                if not isinstance(series, dict):
                    continue
                asin = _text(series.get("asin") or series.get("id"))
                name = _text(series.get("title") or series.get("name"))
                if not asin or not name or asin in seen:
                    continue
                seen.add(asin)
                options.append({"value": f"asin:{asin}", "label": name})
        return options[:15]

    def _fetch_series_books(self, series_asin: str, page: int, limit: int) -> SearchResult:
        """Load a cached page of one French-preferred edition per series volume."""
        return self._fetch_series_books_cached(
            self.marketplace, self.french_only, series_asin, page, limit
        )

    @cacheable(
        ttl_key="METADATA_CACHE_SEARCH_TTL", ttl_default=300, key_prefix="audible:series:books:v1"
    )
    def _fetch_series_books_cached(
        self,
        marketplace: str,
        french_only: bool,
        series_asin: str,
        page: int,
        limit: int,
    ) -> SearchResult:
        """Cache series pages independently for each marketplace and language setting."""
        return self._fetch_series_books_uncached(marketplace, french_only, series_asin, page, limit)

    def _fetch_series_books_uncached(
        self,
        marketplace: str,
        french_only: bool,
        series_asin: str,
        page: int,
        limit: int,
    ) -> SearchResult:
        """Fetch one French-preferred edition per series volume."""
        empty = SearchResult(books=[], page=page, total_found=0, has_more=False)
        payload = self._request(
            "catalog/products",
            {
                "asins": series_asin,
                "num_results": 1,
                "response_groups": "relationships,product_attrs",
            },
        )
        series_products = _product_items(payload)
        if not series_products:
            return empty
        series_product = series_products[0]
        relationships = series_product.get("relationships")
        if not isinstance(relationships, list):
            return empty

        # Audible often lists several editions (different release years / narrators)
        # as separate child products for the same volume. Keep their shared sequence
        # number and choose the French edition with the newest release date.
        editions_by_position: dict[float | str, list[str]] = {}
        seen_asins: set[str] = set()
        ordered_positions: list[float | str] = []
        for relation in relationships:
            if not isinstance(relation, dict):
                continue
            asin = _text(relation.get("asin"))
            if (
                relation.get("relationship_to_product") != "child"
                or relation.get("relationship_type") != "series"
                or not asin
                or asin.upper() in seen_asins
            ):
                continue
            seen_asins.add(asin.upper())
            try:
                position: float | str = float(str(relation.get("sequence")).replace(",", "."))
            except TypeError, ValueError:
                # Unknown sequence values must not collapse unrelated editions.
                position = f"unknown:{asin.upper()}"
            if position not in editions_by_position:
                editions_by_position[position] = []
                ordered_positions.append(position)
            editions_by_position[position].append(asin)

        ordered_positions.sort(key=lambda value: (isinstance(value, str), value))
        if not ordered_positions:
            return empty

        products: dict[str, dict[str, Any]] = {}
        all_asins = [
            asin for position in ordered_positions for asin in editions_by_position[position]
        ]
        for offset in range(0, len(all_asins), _MAX_RESULTS):
            batch = all_asins[offset : offset + _MAX_RESULTS]
            book_payload = self._request(
                "catalog/products",
                {
                    "asins": ",".join(batch),
                    "num_results": len(batch),
                    "response_groups": _RESPONSE_GROUPS,
                },
            )
            products.update(
                {str(item.get("asin") or "").upper(): item for item in _product_items(book_payload)}
            )

        selected: list[tuple[float | str, BookMetadata]] = []
        for position in ordered_positions:
            candidates: list[tuple[tuple[int, int, str], BookMetadata]] = []
            for asin in editions_by_position[position]:
                product = products.get(asin.upper())
                if not product:
                    continue
                book = _parse_product(product, marketplace)
                if not book:
                    continue
                release = _release_date(product)
                # French editions win; among them, prefer the most recent release.
                # ASIN is a stable final tie-breaker for deterministic results.
                rank = (
                    1 if _is_french_language(book.language) else 0,
                    release.toordinal() if release else 0,
                    book.provider_id,
                )
                candidates.append((rank, book))
            if not candidates:
                continue
            _rank, chosen = max(candidates, key=lambda item: item[0])
            if french_only and not _is_french_language(chosen.language):
                continue
            selected.append((position, chosen))

        total = len(selected)
        offset = max(page - 1, 0) * max(limit, 1)
        page_items = selected[offset : offset + max(limit, 1)]
        series_name = _text(series_product.get("title") or series_product.get("name"))
        books: list[BookMetadata] = []
        for position, book in page_items:
            book.series_id = series_asin
            book.series_name = series_name or book.series_name
            book.series_position = position if isinstance(position, float) else book.series_position
            book.series_count = total
            books.append(book)
        return SearchResult(
            books=books,
            page=page,
            total_found=total,
            has_more=offset + len(page_items) < total,
        )

    def search_paginated(self, options: MetadataSearchOptions) -> SearchResult:
        """Search Audible with stable release-date ordering across API pages."""
        series_value = str(options.fields.get("series", "")).strip()
        if series_value:
            series_asin = series_value.removeprefix("id:").removeprefix("asin:").strip().upper()
            if not re.fullmatch(r"[A-Z0-9]{10}", series_asin):
                return SearchResult(books=[], page=options.page, total_found=0, has_more=False)
            return self._fetch_series_books(series_asin, options.page, options.limit)

        if options.sort == SortOrder.TRENDING:
            # Keep the sort result identical to the Audible "Tendances" homepage
            # carousel: both use the same native bestseller chart and ordering.
            return self.discover("trending", limit=20, page=options.page, user_id=options.user_id)

        if options.sort in {SortOrder.NEWEST, SortOrder.OLDEST}:
            # Audible exposes -ReleaseDate / ReleaseDate, but no server-side
            # released-only filter. Fetch successive pages, then apply the date
            # cutoff and ordering locally so preorders never appear as releases.
            page_size = min(max(options.limit, 1), _MAX_RESULTS)
            collected: dict[str, tuple[date, BookMetadata]] = {}
            raw_total = 0
            raw_page = 1
            scan_limit = 20
            required_count = options.page * page_size + 1

            while raw_page <= scan_limit and len(collected) < required_count:
                page_options = MetadataSearchOptions(
                    query=options.query,
                    limit=page_size,
                    page=raw_page,
                    sort=options.sort,
                    fields=options.fields,
                    user_id=options.user_id,
                    search_type=options.search_type,
                )
                payload = self._search_payload(page_options)
                products = _product_items(payload)
                if isinstance(payload, dict):
                    response = payload.get("response")
                    metadata = response if isinstance(response, dict) else payload
                    value = metadata.get("total_results") or metadata.get("totalResults")
                    if value is not None:
                        with suppress(TypeError, ValueError):
                            raw_total = int(value)

                for product in products:
                    release_date = _release_date(product)
                    book = _parse_product(product, self.marketplace)
                    if not release_date or not book:
                        continue
                    if options.sort == SortOrder.NEWEST and release_date > datetime.now(UTC).date():
                        continue
                    if self.french_only and not _is_french_language(book.language):
                        continue
                    collected[book.provider_id] = (release_date, book)

                if (
                    not products
                    or len(products) < page_size
                    or (raw_total and raw_page * page_size >= raw_total)
                ):
                    break
                raw_page += 1

            ordered = sorted(
                collected.values(),
                key=lambda item: item[0],
                reverse=options.sort == SortOrder.NEWEST,
            )
            start = (options.page - 1) * page_size
            page_items = ordered[start : start + page_size]
            has_more = len(ordered) > start + page_size or raw_page > scan_limit
            return SearchResult(
                books=[book for _, book in page_items],
                page=options.page,
                total_found=len(ordered),
                has_more=has_more,
            )

        payload = self._search_payload(options)
        products = _product_items(payload)
        books = [
            book
            for product in products
            if (book := _parse_product(product, self.marketplace))
            and (not self.french_only or _is_french_language(book.language))
        ]

        total_found = 0
        if isinstance(payload, dict):
            response = payload.get("response")
            metadata = response if isinstance(response, dict) else payload
            raw_total = metadata.get("total_results") or metadata.get("totalResults")
            if raw_total is not None:
                with suppress(TypeError, ValueError):
                    total_found = int(raw_total)

        has_more = (
            options.page * options.limit < total_found
            if total_found > 0
            else len(products) >= min(max(options.limit, 1), _MAX_RESULTS)
        )
        return SearchResult(
            books=books,
            page=options.page,
            total_found=total_found,
            has_more=has_more,
        )

    def search(self, options: MetadataSearchOptions) -> list[BookMetadata]:
        if options.search_type == SearchType.ISBN:
            return []
        payload = self._search_payload(options)
        results = []
        for product in _product_items(payload):
            book = _parse_product(product, self.marketplace)
            if book and (not self.french_only or _is_french_language(book.language)):
                results.append(book)
        return results

    def get_book(self, book_id: str) -> BookMetadata | None:
        asin = book_id.strip().upper()
        if not asin:
            return None
        return self._get_book_cached(self.marketplace, asin)

    @cacheable(ttl_key="METADATA_CACHE_BOOK_TTL", ttl_default=600, key_prefix="audible:book:v1")
    def _get_book_cached(self, marketplace: str, asin: str) -> BookMetadata | None:
        """Cache book details by marketplace and ASIN."""
        payload = self._request(
            f"catalog/products/{quote(asin)}",
            {"response_groups": _RESPONSE_GROUPS},
        )
        products = _product_items(payload)
        if not products and isinstance(payload, dict):
            product = payload.get("product")
            if isinstance(product, dict):
                products = [product]
        return _parse_product(products[0], marketplace) if products else None

    def search_by_isbn(self, isbn: str) -> BookMetadata | None:
        # Audible identifies audiobook editions by ASIN, not ISBN.
        return None


@register_provider_kwargs("audible")
def _audible_provider_kwargs() -> dict[str, Any]:
    return {
        "marketplace": app_config.get("AUDIBLE_MARKETPLACE", "fr"),
        "french_only": app_config.get("AUDIBLE_FRENCH_ONLY", False),
    }


def _test_audible_connection(current_values: dict[str, Any] | None = None) -> dict[str, Any]:
    values = current_values or {}
    marketplace = str(
        values.get("AUDIBLE_MARKETPLACE") or app_config.get("AUDIBLE_MARKETPLACE", "fr")
    )
    provider = AudibleProvider(marketplace=marketplace)
    payload = provider._request(
        "catalog/search",
        {
            "keywords": "Harry Potter",
            "content_type": "Audiobook",
            "num_results": 1,
            "response_groups": "product_attrs",
        },
    )
    if payload is None:
        return {
            "success": False,
            "message": "Impossible de joindre le catalogue Audible. Vérifiez la connexion réseau ou le marketplace.",
        }
    if _product_items(payload):
        return {
            "success": True,
            "message": f"Connexion au catalogue Audible ({marketplace}) réussie.",
        }
    return {
        "success": False,
        "message": "Audible répond, mais aucun résultat n'a été retourné par le catalogue.",
    }


@register_settings("audible", "Audible", icon="headphones", order=52, group="metadata_providers")
def audible_settings() -> list[SettingsField]:
    return [
        HeadingField(
            key="audible_heading",
            title="Audible",
            description="Catalogue public de livres audio Audible. Aucun identifiant de compte Audible n'est nécessaire.",
            link_url="https://www.audible.fr",
            link_text="audible.fr",
        ),
        CheckboxField(
            key="AUDIBLE_ENABLED",
            label="Activer Audible",
            description="Rendre Audible disponible comme fournisseur de métadonnées pour les livres audio.",
            default=False,
        ),
        SelectField(
            key="AUDIBLE_MARKETPLACE",
            label="Catalogue Audible",
            description="Le marketplace détermine les langues et les éditions disponibles. France est sélectionné par défaut.",
            options=_AUDIBLE_MARKETPLACES,
            default="fr",
        ),
        CheckboxField(
            key="AUDIBLE_FRENCH_ONLY",
            label="Afficher uniquement les livres en français",
            description="Masquer les livres audio dont la langue n'est pas identifiée comme français, y compris lorsque la langue est inconnue.",
            default=False,
        ),
        ActionButton(
            key="test_connection",
            label="Tester la connexion",
            description="Vérifier l'accès au catalogue public Audible.",
            style="primary",
            callback=_test_audible_connection,
        ),
    ]
