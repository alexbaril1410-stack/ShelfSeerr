"""Rule-based scoring for Prowlarr book releases.

The scorer deliberately distinguishes a book title from its series name. A series
match is useful context, but it must not make every sequel look like the requested
volume. Missing release metadata never triggers a negative rule.
"""

from __future__ import annotations

import re
import unicodedata
from typing import TYPE_CHECKING, Any

from shelfmark.core.config import config

if TYPE_CHECKING:
    from shelfmark.release_sources import Release

_NUMBER = re.compile(r"-?\d+(?:\.\d+)?")
_PLACEHOLDER = re.compile(r"{{\s*([a-z_]+)\s*}}", re.IGNORECASE)


def _text(value: object) -> str:
    raw = unicodedata.normalize("NFKD", str(value or "").casefold())
    raw = "".join(char for char in raw if not unicodedata.combining(char))
    return re.sub(r"[^\w]+", " ", raw, flags=re.UNICODE).strip()


def _num(value: object) -> float | None:
    match = _NUMBER.search(str(value or "").replace(",", "."))
    try:
        return float(match.group()) if match else None
    except ValueError:
        return None


def _first(*values: object) -> object | None:
    return next((v for v in values if v is not None and str(v).strip()), None)


def _volume_from_title(title: str, series_name: str | None = None) -> float | None:
    """Extract explicit volume markers without mistaking publication years/bitrates."""
    patterns = (
        r"\b(?:tome|tom[eé]|t)\.?\s*0*(\d+(?:\.\d+)?)\b",
        r"\b(?:vol(?:ume)?)\.?\s*0*(\d+(?:\.\d+)?)\b",
        r"\b(?:season|saison)\s*0*(\d+(?:\.\d+)?)\b",
        r"\b#\s*0*(\d+(?:\.\d+)?)\b",
    )
    for pattern in patterns:
        match = re.search(pattern, title, re.IGNORECASE)
        if match:
            return _num(match.group(1))

    # Common release convention: "Series Name 2 - Book subtitle".
    if series_name:
        match = re.search(
            re.escape(series_name) + r"\s+(\d{1,2})(?=\s*(?:[-:–—.]|$))",
            title,
            re.IGNORECASE,
        )
        if match:
            return _num(match.group(1))
    return None


def release_author_matches_book(release: Release, book: Any) -> bool:
    """Return whether the requested author is present in release metadata or title."""
    requested = _first(
        getattr(book, "search_author", None),
        ", ".join(getattr(book, "authors", []) or []),
    )
    if not requested:
        return False

    author = _text(requested).split()
    if not author:
        return False

    candidates = [
        _text(release.extra.get("author")),
        _text(release.title),
    ]
    for candidate in candidates:
        tokens = candidate.split()
        if any(
            tokens[index : index + len(author)] == author
            for index in range(len(tokens) - len(author) + 1)
        ):
            return True
    return False


def _title_tokens(value: object) -> list[str]:
    """Normalize a title while tolerating a dropped French elision apostrophe.

    Trackers often flatten "L'Ogive" to "Logive". Treat "l ogive" and
    "logive" as equivalent, without merging "d une" into "dune" (which would
    create the well-known Dune / d'une false positive).
    """
    tokens = _text(value).split()
    normalized: list[str] = []
    index = 0
    while index < len(tokens):
        if tokens[index] == "l" and index + 1 < len(tokens):
            normalized.append("l" + tokens[index + 1])
            index += 2
            continue
        normalized.append(tokens[index])
        index += 1
    return normalized


def _contains_title(offered: list[str], wanted: list[str]) -> bool:
    if not wanted or len(wanted) > len(offered):
        return False
    width = len(wanted)
    return any(
        offered[index : index + width] == wanted for index in range(len(offered) - width + 1)
    )


def release_title_matches_book(release: Release, book: Any) -> bool:
    """Reject obvious title false positives while accepting common release naming variants.

    Match the full book title (including localized alternatives), tolerate the
    dropped apostrophe in French elisions, or accept an exact series + volume
    match when the tracker prefixes the subtitle with its series name.
    """
    requested_titles = [
        getattr(book, "search_title", None),
        getattr(book, "title", None),
        *list((getattr(book, "titles_by_language", {}) or {}).values()),
    ]
    wanted_titles = []
    seen_titles: set[tuple[str, ...]] = set()
    for value in requested_titles:
        tokens = _title_tokens(value)
        key = tuple(tokens)
        if tokens and key not in seen_titles:
            wanted_titles.append(tokens)
            seen_titles.add(key)

    if not wanted_titles:
        return True

    raw_title = release.extra.get("book_title") or release.title
    offered = _title_tokens(raw_title)
    if not offered:
        return False

    for wanted in wanted_titles:
        if not _contains_title(offered, wanted):
            continue

        # A four-digit numeric book title is easily confused with a publication
        # year. Do not accept it when it is explicitly formatted as a year.
        if len(wanted) == 1 and wanted[0].isdigit() and len(wanted[0]) == 4:
            if not release_author_matches_book(release, book):
                continue
            raw = str(raw_title or "")
            if re.search(
                rf"(?:\(\s*{re.escape(wanted[0])}\s*\)|"
                rf"\[\s*{re.escape(wanted[0])}\s*\])",
                raw,
                re.IGNORECASE,
            ):
                continue
        return True

    # Some trackers publish "Series T02 - Subtitle" instead of the standalone
    # book title. Accept only when both the series name and the requested volume
    # are explicitly present; a series-name match alone is never sufficient.
    series_name = getattr(book, "series_name", None)
    requested_volume = getattr(book, "series_position", None)
    if series_name and requested_volume is not None:
        series_tokens = _title_tokens(series_name)
        if series_tokens and _contains_title(offered, series_tokens):
            actual_volume = _volume_from_title(str(release.title or ""), str(series_name))
            expected_volume = _num(requested_volume)
            if (
                actual_volume is not None
                and expected_volume is not None
                and actual_volume == expected_volume
            ):
                return True

    return False


def _is_multi_volume_bundle(release: Release, book: Any) -> str | None:
    """Return the volume range for a bundle in the requested series.

    Release names use several separators, including T01-T04, T01 à T04
    and tracker-normalized forms such as T01.a.T04. Accept punctuation around
    the range connector, but require explicit volume markers to avoid interpreting
    years or unrelated numeric ranges as a compilation.
    """
    series_name = getattr(book, "series_name", None)
    if not series_name:
        return None
    title = str(release.title or "")
    if not _contains_title(_title_tokens(title), _title_tokens(series_name)):
        return None

    volume_range = re.compile(
        r"\b(?:tome|tom[eé]|t|vol(?:ume)?)\.?[\s._-]*0*\d{1,2}"
        r"[\s._-]*(?:à|a|to|[-–—])[\s._-]*"
        r"(?:tome|tom[eé]|t|vol(?:ume)?)?\.?[\s._-]*0*\d{1,2}\b",
        re.IGNORECASE,
    )
    match = volume_range.search(title)
    return match.group(0) if match else None


def _release_language_signal(release: Release) -> str | None:
    """Infer an explicit language marker from the release title when metadata is absent."""
    title = str(release.title or "")
    # Check explicit French tags first; VO/ENG/EN markers are not inferred from
    # arbitrary words, only standalone tokens or bracketed release labels.
    if re.search(
        r"(?:^|[\s._\[\](){}-])(?:VF|VFF|VFQ|FR|FRA)(?:$|[\s._\[\](){}-])",
        title,
        re.IGNORECASE,
    ):
        return "fr"
    if re.search(
        r"(?:^|[\s._\[\](){}-])(?:VO|VOSTFR|VOST|ENG)(?:$|[\s._\[\](){}-])",
        title,
        re.IGNORECASE,
    ):
        return "vo"
    return None


def _requested_language_is_french(book: Any) -> bool:
    language = str(getattr(book, "language", "") or "").strip().casefold()
    if language in {"fr", "fra", "fre", "french", "français", "francais"}:
        return True
    localized = getattr(book, "titles_by_language", {}) or {}
    return any(str(key).casefold() in {"fr", "fra", "fre", "french"} for key in localized)


def _actual(release: Release, field: str, book: Any) -> object | None:
    extra = release.extra or {}
    attrs = extra.get("torznab_attrs")
    attrs = attrs if isinstance(attrs, dict) else {}
    if field == "title":
        return _first(extra.get("book_title"), release.title)
    if field == "series":
        return _first(extra.get("series_name"), extra.get("series"))
    if field == "volume":
        # A compilation is not an individual volume, even when its first volume
        # matches the requested one (for example T01-T04 while requesting T01).
        if _is_multi_volume_bundle(release, book):
            return None
        value = _first(extra.get("series_position"), extra.get("volume"))
        if value is not None:
            return value
        series = getattr(book, "series_name", None)
        return _volume_from_title(release.title or "", str(series) if series else None)
    if field == "multi_volume_bundle":
        return "true" if _is_multi_volume_bundle(release, book) else "false"
    if field == "author":
        return extra.get("author")
    if field == "language":
        return _first(release.language, extra.get("language"), _release_language_signal(release))
    if field == "format":
        formats = extra.get("formats") or []
        match = re.search(
            r"\b(epub|mobi|azw3?|pdf|cbz|cbr|fb2|djvu|m4b|mp3|m4a)\b",
            release.title or "",
            re.IGNORECASE,
        )
        return _first(release.format, *formats, match.group(1) if match else None)
    if field == "indexer":
        return release.indexer
    if field == "bitrate":
        return _first(extra.get("bitrate_value"), attrs.get("bitrate"))
    if field == "sample_rate":
        return _first(extra.get("sample_rate"), attrs.get("samplerate"), attrs.get("sample_rate"))
    if field == "codec":
        match = re.search(
            r"\b(flac|mp3|aac|m4b|opus|ogg|wav)\b", release.title or "", re.IGNORECASE
        )
        return _first(extra.get("codec"), attrs.get("codec"), match.group(1) if match else None)
    if field == "channels":
        return _first(extra.get("channels"), attrs.get("channels"))
    if field == "duration":
        return _first(extra.get("duration"), attrs.get("duration"), attrs.get("runtime"))
    return None


def _expected(value: object, book: Any) -> str | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    variables = {
        "book_title": _first(getattr(book, "search_title", None), getattr(book, "title", None)),
        "series_name": getattr(book, "series_name", None),
        "requested_volume": getattr(book, "series_position", None),
        "book_author": _first(
            getattr(book, "search_author", None),
            ", ".join(getattr(book, "authors", []) or []),
        ),
    }
    has_placeholder = bool(_PLACEHOLDER.search(raw))
    resolved = _PLACEHOLDER.sub(
        lambda match: str(variables.get(match.group(1).lower()) or ""), raw
    ).strip()
    if has_placeholder and (not resolved or "{{" in resolved):
        return None
    return resolved or None


def _matches(actual: object, expected: str, operator: str) -> bool:
    if operator == "exists":
        return actual is not None and bool(str(actual).strip())
    if operator == "missing":
        return actual is None or not str(actual).strip()
    if actual is None or not str(actual).strip():
        return False

    actual_text, expected_text = _text(actual), _text(expected)
    if operator in {"greater_than", "greater_or_equal", "less_than", "less_or_equal"}:
        left, right = _num(actual), _num(expected)
        if left is None or right is None:
            return False
        return {
            "greater_than": left > right,
            "greater_or_equal": left >= right,
            "less_than": left < right,
            "less_or_equal": left <= right,
        }[operator]
    if operator in {"equals", "not_equals"}:
        left, right = _num(actual), _num(expected)
        equal = (
            left == right
            if left is not None and right is not None
            else actual_text == expected_text
        )
        return equal if operator == "equals" else not equal
    if operator == "contains":
        return bool(expected_text) and expected_text in actual_text
    if operator == "not_contains":
        return bool(expected_text) and expected_text not in actual_text
    if operator == "regex":
        try:
            return re.search(expected, str(actual), re.IGNORECASE) is not None
        except re.error:
            return False
    return False


def score_release(release: Release, book: Any, content_type: str) -> int:
    """Apply the configured scoring profile and store a rule-by-rule explanation."""
    is_audio = content_type == "audiobook"
    enabled_key = "CUSTOM_SCORES_AUDIOBOOKS_ENABLED" if is_audio else "CUSTOM_SCORES_EBOOKS_ENABLED"
    rules_key = "CUSTOM_SCORES_AUDIOBOOK_RULES" if is_audio else "CUSTOM_SCORES_EBOOK_RULES"
    if not config.get(enabled_key, True):
        release.extra["custom_score"] = 0
        release.extra["custom_score_breakdown"] = []
        return 0

    allowed = {
        "title",
        "series",
        "volume",
        "author",
        "language",
        "format",
        "indexer",
        "bitrate",
        "sample_rate",
        "codec",
        "channels",
        "duration",
        "multi_volume_bundle",
    }
    total = 0
    breakdown: list[dict[str, Any]] = []

    # Language is a hard relevance signal for a French request. Indexers often
    # omit Torznab language metadata, so inspect explicit release tags such as
    # [VO], [ENG], [FR] and [VFF] as well. Do not assume an untagged release is VO.
    # French bonuses remain configurable through the ordinary rules below; this
    # avoids silently adding a second bonus when a user has configured one.
    if _requested_language_is_french(book):
        language_signal = _first(
            release.language,
            (release.extra or {}).get("language"),
            _release_language_signal(release),
        )
        normalized_language = str(language_signal or "").strip().casefold()
        if normalized_language in {"vo", "eng", "en", "english", "anglais"}:
            total -= 300
            breakdown.append(
                {
                    "name": "Version originale (non française)",
                    "field": "language",
                    "score": -300,
                    "matched_value": str(language_signal),
                }
            )
    raw_rules = config.get(rules_key, [])
    rules = raw_rules if isinstance(raw_rules, list) else []
    for rule in rules:
        if not isinstance(rule, dict) or not rule.get("enabled", True):
            continue
        field = str(rule.get("field") or "")
        operator = str(rule.get("operator") or "")
        if field not in allowed:
            continue
        expected = _expected(rule.get("value"), book)
        if expected is None and operator not in {"exists", "missing"}:
            continue
        actual = _actual(release, field, book)
        if not _matches(actual, expected or "", operator):
            continue
        points_value = _num(rule.get("score"))
        if points_value is None:
            continue
        points = int(points_value)
        total += points
        breakdown.append(
            {
                "name": str(rule.get("name") or field),
                "field": field,
                "score": points,
                "matched_value": str(actual) if actual is not None else None,
            }
        )

    release.extra["custom_score"] = total
    release.extra["custom_score_breakdown"] = breakdown
    return total


def minimum_score(content_type: str) -> int:
    """Return the active score threshold, or zero when scoring is disabled."""
    is_audio = content_type == "audiobook"
    enabled_key = "CUSTOM_SCORES_AUDIOBOOKS_ENABLED" if is_audio else "CUSTOM_SCORES_EBOOKS_ENABLED"
    if not config.get(enabled_key, True):
        return 0

    key = "CUSTOM_SCORES_AUDIOBOOK_MINIMUM" if is_audio else "CUSTOM_SCORES_EBOOK_MINIMUM"
    return int(_num(config.get(key, 0)) or 0)
