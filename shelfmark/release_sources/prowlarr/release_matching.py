"""Release-title and author matching helpers for Prowlarr."""

from __future__ import annotations

import re
import unicodedata
from typing import TYPE_CHECKING, Any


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

    # Common release conventions: "Series Name 2 - Subtitle" and
    # "Series.Name.02.Subtitle". Trackers frequently replace spaces with dots.
    if series_name:
        series_pattern = r"[\\W_]+".join(
            re.escape(token) for token in _text(series_name).split()
        )
        match = re.search(
            series_pattern + r"[\\W_]+0*(\d{1,2})(?=\\s*(?:[-:–—.]|$))",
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

    series_name = getattr(book, "series_name", None)
    requested_volume = getattr(book, "series_position", None)
    expected_volume = _num(requested_volume) if requested_volume is not None else None
    actual_volume = _volume_from_title(str(release.title or ""), str(series_name or ""))

    # An explicit different volume is a hard mismatch, even when the series name
    # itself is also the title of book 1 (e.g. "Dungeon Crawler Carl T05").
    if (
        expected_volume is not None
        and actual_volume is not None
        and actual_volume != expected_volume
    ):
        return False

    # A matching series + explicit volume is sufficient when trackers use the
    # series title and the translated subtitle instead of the metadata title.
    if (
        series_name
        and expected_volume is not None
        and actual_volume is not None
        and actual_volume == expected_volume
        and _contains_title(offered, _title_tokens(series_name))
    ):
        return True

    for wanted in wanted_titles:
        if not _contains_title(offered, wanted):
            continue

        # A four-digit numeric book title is easily confused with a publication
        # year. Do not accept it when it is explicitly formatted as a year.
        if len(wanted) == 1 and wanted[0].isdigit() and len(wanted[0]) == 4:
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

