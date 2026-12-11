"""Release-title and author matching helpers for Prowlarr."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from shelfmark.core.author_match import AUTHOR_MISMATCH, author_affinity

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


def _volume_markers(title: str) -> list[tuple[float, float | None]]:
    """Return explicit volume markers and optional inclusive bundle endpoints."""
    markers: list[tuple[float, float | None]] = []
    patterns = (
        r"\b(?:tome|tom[eé]|t)\.?\s*0*(\d+(?:\.\d{1,2})?)(?:[\s._]*(?:à|a|[-–—])[\s._]*(?:tome|tom[eé]|t)?\.?\s*0*(\d+))?\b",
        r"\b(?:vol(?:ume)?)\.?\s*0*(\d+(?:\.\d{1,2})?)\b",
        r"\b(?:season|saison)\s*0*(\d+(?:\.\d{1,2})?)\b",
        r"\b#\s*0*(\d+(?:\.\d{1,2})?)\b",
    )
    for pattern in patterns:
        for match in re.finditer(pattern, title, re.IGNORECASE):
            start = _num(match.group(1))
            end = _num(match.group(2)) if match.lastindex and match.lastindex >= 2 else None
            if start is not None:
                markers.append((start, end))
    return markers


def _volume_from_title(title: str, series_name: str | None = None) -> float | None:
    """Extract a volume without swallowing the following four-digit year."""
    markers = _volume_markers(title)
    if markers:
        return markers[0][0]

    if series_name:
        series_tokens = _text(series_name).split()
        if series_tokens:
            series_pattern = r"[\W_]+".join(re.escape(token) for token in series_tokens)
            match = re.search(
                series_pattern + r"[\W_]+[\[(]?0*(\d{1,2})(?:[\])])?(?=\s*(?:[-:–—.]|$))",
                title,
                re.IGNORECASE,
            )
            if match:
                return _num(match.group(1))
    return None


def _volume_contains_requested(title: str, series_name: str, requested: float) -> bool:
    markers = _volume_markers(title)
    for start, end in markers:
        if start == requested or (end is not None and start <= requested <= end):
            return True
    if len(markers) > 1 and _is_bundle_title(title):
        starts = [start for start, _end in markers]
        if min(starts) <= requested <= max(starts):
            return True
    detected = _volume_from_title(title, series_name)
    return detected is not None and detected == requested


def _is_bundle_title(title: str) -> bool:
    markers = _volume_markers(title)
    return (
        any(end is not None for _start, end in markers)
        or len(markers) > 1
        or bool(
            re.search(
                r"\b(?:integrale|intégrale|omnibus|coffret|bundle|trilogie|trilogy|cycle|saga\s+(?:compl[eè]te|int[eé]grale)|"
                r"collection|complete\s+collection|collection\s+complete|pack|volumes?\s+complets?)\b",
                _text(title),
            )
        )
    )


def _volume_relation(title: str, series_name: str, expected: float) -> str:
    """Return exact, included, split-edition, missing or different."""
    if _volume_contains_requested(title, series_name, expected):
        detected = _volume_from_title(title, series_name)
        return "exact" if detected == expected else "included"
    detected = _volume_from_title(title, series_name)
    if detected is None:
        return "missing"
    # Hardcover can number a translated split volume 2.1 while trackers use T002.
    if expected % 1 and int(expected) == int(detected):
        return "split-edition"
    return "different"


def _title_tokens(value: object) -> list[str]:
    """Normalize a title while tolerating a dropped French elision apostrophe."""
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


_COMMON_TITLE_WORDS = {
    "a",
    "an",
    "and",
    "of",
    "the",
    "to",
    "in",
    "le",
    "la",
    "les",
    "un",
    "une",
    "des",
    "du",
    "de",
    "d",
    "l",
    "et",
    "au",
    "aux",
    "en",
    "pour",
    "sur",
}


def _title_match_strength(offered: list[str], wanted: list[str]) -> int:
    significant = [token for token in wanted if token not in _COMMON_TITLE_WORDS]
    if not significant:
        significant = wanted
    offered_set = set(offered)
    return sum(1 for token in significant if token in offered_set)


def _author_tokens(book: Any) -> list[str]:
    requested = _first(
        getattr(book, "search_author", None),
        ", ".join(getattr(book, "authors", []) or []),
    )
    return _text(requested).split() if requested else []


def _author_matches_text(value: object, author_tokens: list[str]) -> bool:
    if not author_tokens:
        return False
    tokens = _text(value).split()
    width = len(author_tokens)
    if any(
        tokens[index : index + width] == author_tokens for index in range(len(tokens) - width + 1)
    ):
        return True
    # Tracker filenames often collapse names (KingStephen) or reverse them
    # (OrwellGeorge). Compare compact full-name forms, not isolated surnames.
    compact = "".join(tokens)
    wanted = "".join(author_tokens)
    reversed_wanted = "".join(reversed(author_tokens))
    return bool(wanted and (wanted in compact or reversed_wanted in compact))


def release_author_matches_book(release: Any, book: Any) -> bool:
    """Return whether the requested author is present in release metadata or filename."""
    author_tokens = _author_tokens(book)
    return any(
        _author_matches_text(value, author_tokens)
        for value in (
            release.extra.get("author"),
            release.title,
            release.extra.get("torrent_title"),
            release.extra.get("book_title"),
        )
    )


def _filename_author_after_title(release: Release, book: Any) -> str | None:
    """Infer an explicit trailing author only when it follows the matched title."""

    def tokens_with_display(value: object) -> tuple[list[str], list[str]]:
        display = re.findall(r"\w+", str(value or ""), flags=re.UNICODE)
        normalized = [_text(token) for token in display]
        index = 0
        while index < len(normalized):
            if normalized[index] == "l" and index + 1 < len(normalized):
                normalized[index] += normalized[index + 1]
                display[index] = f"{display[index]}'{display[index + 1]}"
                del normalized[index + 1]
                del display[index + 1]
            index += 1
        return normalized, display

    requested_titles = [
        getattr(book, "search_title", None),
        getattr(book, "title", None),
        getattr(book, "subtitle", None),
        *list((getattr(book, "titles_by_language", {}) or {}).values()),
    ]
    ignored = _COMMON_TITLE_WORDS | {
        "fr",
        "fra",
        "french",
        "vf",
        "vff",
        "vfq",
        "multi",
        "eng",
        "english",
        "epub",
        "pdf",
        "mobi",
        "azw3",
        "cbz",
        "cbr",
        "mp3",
        "m4b",
        "flac",
        "aac",
        "opus",
        "ogg",
        "notag",
        "toner",
        "scantrad",
        "integrale",
        "intégrale",
        "omnibus",
        "edition",
        "illustree",
        "illustrated",
    }
    for raw in (
        release.extra.get("torrent_title"),
        release.title,
    ):
        offered, display_tokens = tokens_with_display(raw)
        for value in requested_titles:
            wanted = _title_tokens(value)
            if not wanted or (len(wanted) == 1 and wanted[0].isdigit()):
                continue
            width = len(wanted)
            for position in range(len(offered) - width + 1):
                if offered[position : position + width] != wanted:
                    continue
                suffix = offered[position + width :]
                display_suffix = display_tokens[position + width :]
                while suffix and (
                    suffix[-1] in ignored
                    or suffix[-1].isdigit()
                    or re.fullmatch(r"\d{4}", suffix[-1])
                ):
                    suffix.pop()
                    display_suffix.pop()
                if len(suffix) < 2:
                    continue
                candidate = suffix[-2:]
                if all(
                    len(token) >= 3 and token not in ignored and token.isalpha()
                    for token in candidate
                ):
                    return " ".join(display_suffix[-2:])
    return None


def _single_token_title_matches(
    wanted: list[str],
    offered: list[str],
    author_matches: bool,
) -> bool:
    """Avoid matching a one-word title buried in another book's subtitle."""
    if len(wanted) != 1 or wanted[0].isdigit():
        return False
    try:
        index = offered.index(wanted[0])
    except ValueError:
        return False
    if author_matches and index <= 3:
        return True

    # A title-led, explicitly labelled graphic adaptation is still the
    # requested work even when its adapter/illustrator differs from the author.
    adaptation_markers = (
        ("roman", "graphique"),
        ("graphic", "novel"),
        ("bande", "dessinee"),
        ("adaptation",),
    )
    return index == 0 and any(
        _contains_title(offered, list(marker)) for marker in adaptation_markers
    )


def _numeric_title_matches(wanted: list[str], offered: list[str], author_matches: bool) -> bool:
    """Numeric titles (e.g. 1984) require matching author evidence, not just a year token."""
    if len(wanted) != 1 or not wanted[0].isdigit():
        return False
    try:
        index = offered.index(wanted[0])
    except ValueError:
        return False
    # A numeric title can be mistaken for a publication year or a
    # comic-book character/volume label. Without matching author evidence,
    # only accept it at the very beginning of the release title.
    return author_matches and index <= 3


def _series_title_has_no_work_suffix(
    candidate_titles: list[str], series_tokens: list[str], book: Any
) -> bool:
    """Accept an unnumbered series-title release only when no other work title follows it."""
    author_tokens = _author_tokens(book)
    technical_tokens = {
        "fr",
        "fra",
        "french",
        "vf",
        "vff",
        "vfq",
        "multi",
        "eng",
        "english",
        "epub",
        "pdf",
        "mobi",
        "azw",
        "azw3",
        "cbz",
        "cbr",
        "mp3",
        "m4b",
        "flac",
        "aac",
        "opus",
        "ogg",
        "notag",
        "toner",
        "scantrad",
    }
    for candidate in candidate_titles:
        offered = _title_tokens(candidate)
        for start in range(len(offered) - len(series_tokens) + 1):
            if offered[start : start + len(series_tokens)] != series_tokens:
                continue
            suffix = offered[start + len(series_tokens) :]
            if author_tokens:
                width = len(author_tokens)
                for index in range(len(suffix) - width + 1):
                    if suffix[index : index + width] == author_tokens:
                        del suffix[index : index + width]
                        break
            suffix = [
                token
                for token in suffix
                if token not in technical_tokens
                and not token.isdigit()
                and not re.fullmatch(r"\d+(?:kbps|kbit|mbps)", token)
            ]
            if not suffix:
                return True
    return False


def _specific_requested_title_matches(release: Release, book: Any) -> bool:
    """Return whether a release names this work, not merely its parent series."""
    series_tokens = _title_tokens(getattr(book, "series_name", None))
    requested_titles = [
        getattr(book, "search_title", None),
        getattr(book, "title", None),
        getattr(book, "subtitle", None),
        *(getattr(book, "titles_by_language", {}) or {}).values(),
    ]
    catalogue = getattr(book, "series_titles", {}) or {}
    member_id = str(getattr(book, "provider_id", "") or "")
    if isinstance(catalogue, dict) and member_id:
        aliases = catalogue.get(member_id, [])
        if isinstance(aliases, list):
            requested_titles.extend(aliases)

    candidate_titles = (
        release.title,
        release.extra.get("torrent_title"),
        release.extra.get("book_title"),
    )
    offered_titles = [_title_tokens(value) for value in candidate_titles if value]
    for value in requested_titles:
        wanted = _title_tokens(value)
        # A series label is not sufficient evidence for a particular work.
        if len(wanted) < 2 or (series_tokens and wanted == series_tokens):
            continue
        if any(_contains_title(offered, wanted) for offered in offered_titles):
            return True
    return False


def release_title_matches_book(release: Release, book: Any) -> bool:
    """Match tracker titles while separating title evidence from publication years."""
    series_name = str(getattr(book, "series_name", None) or "")
    requested_volume = getattr(book, "series_position", None)
    expected_volume = _num(requested_volume) if requested_volume is not None else None
    series_tokens = _title_tokens(series_name) if series_name else []
    series_catalogue = getattr(book, "series_titles", {}) or {}
    requested_member_id = str(getattr(book, "provider_id", "") or "")
    requested_titles = [
        getattr(book, "search_title", None),
        getattr(book, "title", None),
        getattr(book, "subtitle", None),
        *list((getattr(book, "titles_by_language", {}) or {}).values()),
    ]
    wanted_titles: list[list[str]] = []
    seen_titles: set[tuple[str, ...]] = set()
    for value in requested_titles:
        title_values = [value]
        base_title = re.sub(
            r"(?:[\s._-]+)(?:tome|tom[eé]|t|vol(?:ume)?)\.?[\s._-]*0*\d+(?:\.\d+)?\s*$",
            "",
            str(value or ""),
            flags=re.IGNORECASE,
        )
        if base_title and base_title != str(value):
            title_values.append(base_title)
        for title_value in title_values:
            tokens = _title_tokens(title_value)
            # When the metadata title is only the series name, matching that
            # generic label would accept every prequel/sequel in the series.
            # Let the explicit series-volume check below decide instead.
            if expected_volume is not None and series_tokens and tokens == series_tokens:
                continue
            key = tuple(tokens)
            if tokens and key not in seen_titles:
                wanted_titles.append(tokens)
                seen_titles.add(key)
    # Include the target work's canonical title, subtitle and edition titles.
    if isinstance(series_catalogue, dict) and requested_member_id:
        aliases = series_catalogue.get(requested_member_id, [])
        if isinstance(aliases, list):
            for alias in aliases:
                tokens = _title_tokens(alias)
                key = tuple(tokens)
                if len(tokens) >= 2 and key not in seen_titles:
                    wanted_titles.append(tokens)
                    seen_titles.add(key)

    if not wanted_titles:
        # A series name alone is not enough to identify a numbered book.
        # The generic series title is deliberately removed from wanted_titles
        # above; when that leaves no specific title evidence, require an
        # explicit matching volume (or a bundle that may contain it).
        if series_tokens and expected_volume is not None:
            candidate_titles = [
                str(release.title or ""),
                str(release.extra.get("torrent_title") or ""),
                str(release.extra.get("book_title") or ""),
            ]
            candidate_titles = list(
                dict.fromkeys(value for value in candidate_titles if value.strip())
            )
            offered_titles = [_title_tokens(value) for value in candidate_titles]
            if not any(_contains_title(offered, series_tokens) for offered in offered_titles):
                return False
            joined_title = " ".join(candidate_titles)
            relation = _volume_relation(joined_title, series_name, expected_volume)
            if relation in {"exact", "included", "split-edition"}:
                return True
            if relation == "missing" and _is_bundle_title(joined_title):
                return True
            if relation == "missing":
                return release_author_matches_book(
                    release, book
                ) and _series_title_has_no_work_suffix(candidate_titles, series_tokens, book)
            return False
        return True

    candidate_titles = [
        str(release.title or ""),
        str(release.extra.get("torrent_title") or ""),
        str(release.extra.get("book_title") or ""),
    ]
    candidate_titles = list(dict.fromkeys(value for value in candidate_titles if value.strip()))
    offered_titles = [_title_tokens(value) for value in candidate_titles]
    offered_titles = [tokens for tokens in offered_titles if tokens]
    if not offered_titles:
        return False

    joined_title = " ".join(candidate_titles)
    author_matches = release_author_matches_book(release, book)

    # A title belonging to a different known work in this exact series is a
    # positive contradiction, even when the release omits an explicit volume number.
    if isinstance(series_catalogue, dict) and series_catalogue:
        for member_id, aliases in series_catalogue.items():
            if str(member_id) == requested_member_id:
                continue
            values = aliases if isinstance(aliases, list) else [aliases]
            for alias in values:
                tokens = _title_tokens(alias)
                if len(tokens) < 2 or (series_tokens and tokens == series_tokens):
                    continue
                # A repeated series label (for example, "Harry Potter") is
                # not a title unique to this member and cannot contradict it.
                # Require the requested author evidence to avoid unrelated
                # books with coincidentally identical subtitles.
                if author_matches and any(
                    _contains_title(offered, tokens) for offered in offered_titles
                ):
                    return False

    if series_tokens and expected_volume is not None:
        has_series = any(_contains_title(offered, series_tokens) for offered in offered_titles)
        if has_series:
            relation = _volume_relation(joined_title, series_name, expected_volume)
            if relation in {"exact", "included", "split-edition"}:
                return True
            if relation == "missing" and _is_bundle_title(joined_title):
                return True
            if relation == "missing":
                specific_title = False
                for wanted in wanted_titles:
                    if wanted[: len(series_tokens)] == series_tokens:
                        remainder = [
                            token
                            for token in wanted[len(series_tokens) :]
                            if token not in {"t", "tome", "vol", "volume", "book", "livre"}
                            and not token.isdigit()
                        ]
                        if remainder:
                            specific_title = True
                            break
                    else:
                        specific_title = True
                        break
                if not specific_title:
                    return author_matches and _series_title_has_no_work_suffix(
                        candidate_titles, series_tokens, book
                    )
            if relation == "different":
                return False

    for wanted in wanted_titles:
        if any(_contains_title(offered, wanted) for offered in offered_titles):
            if len(wanted) == 1:
                if wanted[0].isdigit():
                    if any(
                        _numeric_title_matches(wanted, offered, author_matches)
                        for offered in offered_titles
                    ):
                        return True
                elif any(
                    _single_token_title_matches(wanted, offered, author_matches)
                    for offered in offered_titles
                ):
                    return True
                continue
            return True
        significant = [token for token in wanted if token not in _COMMON_TITLE_WORDS] or wanted
        if not significant:
            continue
        best_overlap = max(_title_match_strength(offered, wanted) for offered in offered_titles)
        required = 1 if len(significant) == 1 else max(2, (len(significant) + 1) // 2)
        if best_overlap >= required and (len(significant) != 1 or author_matches):
            return True

    if series_tokens and any(_contains_title(offered, series_tokens) for offered in offered_titles):
        if expected_volume is None:
            return True
        return _volume_relation(joined_title, series_name, expected_volume) in {
            "exact",
            "included",
            "split-edition",
            "missing",
        } and _is_bundle_title(joined_title)
    return False


class IdentityStatus(StrEnum):
    """Identity validation state, kept separate from release quality scoring."""

    IDENTIFIED = "identified"
    UNCERTAIN = "uncertain"
    REJECTED = "rejected"


@dataclass(frozen=True)
class ReleaseIdentity:
    """Identity verdict and a user-facing explanation for a search result."""

    status: IdentityStatus
    message: str | None = None


def _normalized_isbn(value: object) -> str | None:
    digits = re.sub(r"[^0-9Xx]", "", str(value or "")).upper()
    if len(digits) == 10 and digits[:9].isdigit():
        # ISBN-10 and its 978-prefixed ISBN-13 identify the same edition.
        prefix = "978" + digits[:9]
        checksum = sum(
            int(char) * (1 if index % 2 == 0 else 3) for index, char in enumerate(prefix)
        )
        return prefix + str((10 - checksum % 10) % 10)
    return digits if len(digits) == 13 and digits.isdigit() else None


def classify_release_identity(release: Release, book: Any) -> ReleaseIdentity:
    """Validate identity without treating missing metadata as a contradiction.

    Confirmed contradictions are rejected. Missing author/volume data remains
    uncertain so the release can still be scored using the available metadata.
    """
    requested_isbns = {
        isbn
        for value in (getattr(book, "isbn_13", None), getattr(book, "isbn_10", None))
        if (isbn := _normalized_isbn(value))
    }
    torznab_attrs = release.extra.get("torznab_attrs")
    release_isbn_values = [
        release.extra.get("isbn"),
        torznab_attrs.get("isbn") if isinstance(torznab_attrs, dict) else None,
    ]
    release_isbns = {isbn for value in release_isbn_values if (isbn := _normalized_isbn(value))}
    if requested_isbns and release_isbns:
        if requested_isbns.isdisjoint(release_isbns):
            return ReleaseIdentity(
                IdentityStatus.REJECTED,
                "ISBN différent de celui de l’ouvrage recherché",
            )
        return ReleaseIdentity(IdentityStatus.IDENTIFIED)

    requested_volume = getattr(book, "series_position", None)
    expected_volume = _num(requested_volume) if requested_volume is not None else None
    series_name = str(getattr(book, "series_name", None) or "")
    candidate_titles = " ".join(
        str(value or "")
        for value in (
            release.title,
            release.extra.get("torrent_title"),
            release.extra.get("book_title"),
        )
    )
    actual_volume = _volume_from_title(candidate_titles, series_name)
    volume_relation = (
        _volume_relation(candidate_titles, series_name, expected_volume)
        if expected_volume is not None
        else "missing"
    )

    if expected_volume is not None and volume_relation == "different":
        return ReleaseIdentity(
            IdentityStatus.REJECTED,
            f"Tome {actual_volume:g} détecté, tome {expected_volume:g} recherché",
        )

    title_matches = release_title_matches_book(release, book)
    if not title_matches:
        return ReleaseIdentity(
            IdentityStatus.REJECTED,
            "Ouvrage non identifié : le titre ne correspond pas suffisamment",
        )

    requested_author = _first(
        getattr(book, "search_author", None),
        ", ".join(getattr(book, "authors", []) or []),
    )
    explicit_author = _first(release.extra.get("author"))
    filename_author = _filename_author_after_title(release, book)
    detected_author = explicit_author or filename_author
    if (
        requested_author
        and detected_author
        and author_affinity(requested_author, detected_author) == AUTHOR_MISMATCH
    ):
        if _is_bundle_title(candidate_titles) or re.search(
            r"(?i)roman[ ._-]+graphique|graphic[ ._-]+novel|adaptation|bande[ ._-]+dessinée",
            candidate_titles,
        ):
            return ReleaseIdentity(
                IdentityStatus.UNCERTAIN,
                f"Adaptation ou intégrale : auteur secondaire détecté ({detected_author})",
            )
        return ReleaseIdentity(
            IdentityStatus.REJECTED,
            f"Auteur différent détecté : {detected_author}",
        )

    series_tokens = _title_tokens(series_name) if series_name else []
    has_series_title = bool(
        series_tokens
        and any(
            _contains_title(_title_tokens(value), series_tokens)
            for value in (
                release.title,
                release.extra.get("torrent_title"),
                release.extra.get("book_title"),
            )
        )
    )
    series_volume_confirmed = bool(
        expected_volume is not None
        and volume_relation == "exact"
        and has_series_title
        and not _is_bundle_title(candidate_titles)
    )

    missing: list[str] = []
    if (
        requested_author
        and not release_author_matches_book(release, book)
        and not series_volume_confirmed
    ):
        # An exact series + explicit volume is sufficient identity evidence;
        # otherwise missing author evidence remains a warning, not a rejection.
        missing.append("auteur non vérifié")
    title_equals_series = bool(
        series_name and _title_tokens(getattr(book, "title", None)) == _title_tokens(series_name)
    )
    if expected_volume is not None and volume_relation == "missing":
        if not (
            _specific_requested_title_matches(release, book)
            or (
                expected_volume == 1
                and title_equals_series
                and release_author_matches_book(release, book)
                and not _is_bundle_title(candidate_titles)
            )
        ):
            missing.append(f"tome {expected_volume:g} non vérifié")
    elif expected_volume is not None and volume_relation == "split-edition":
        missing.append(
            f"numérotation d’édition à confirmer ({actual_volume:g} au lieu de {expected_volume:g})"
        )

    if missing:
        return ReleaseIdentity(IdentityStatus.UNCERTAIN, " ; ".join(missing).capitalize())
    if re.search(
        r"(?i)roman graphique|graphic novel|adaptation|bande dessin[eé]e",
        _text(candidate_titles),
    ):
        return ReleaseIdentity(
            IdentityStatus.UNCERTAIN,
            "Adaptation ou édition graphique à vérifier",
        )

    return ReleaseIdentity(IdentityStatus.IDENTIFIED)
