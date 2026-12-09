"""Release-title and author matching helpers for Prowlarr."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from enum import StrEnum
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
        series_pattern = r"[\W_]+".join(
            re.escape(token) for token in _text(series_name).split()
        )
        match = re.search(
            series_pattern + r"[\W_]+0*(\d{1,2})(?=\s*(?:[-:–—.]|$))",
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


_COMMON_TITLE_WORDS = {
    "a", "an", "and", "of", "the", "to", "in",
    "le", "la", "les", "un", "une", "des", "du", "de", "d", "l",
    "et", "au", "aux", "en", "pour", "sur",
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


def _release_has_author(release: Release, author_tokens: list[str]) -> bool:
    if not author_tokens:
        return False
    for value in (release.extra.get("author"), release.title, release.extra.get("torrent_title")):
        tokens = _text(value).split()
        if any(
            tokens[index : index + len(author_tokens)] == author_tokens
            for index in range(len(tokens) - len(author_tokens) + 1)
        ):
            return True
    return False


def release_title_matches_book(release: Release, book: Any) -> bool:
    """Match tracker titles tolerantly, without dropping plausible releases too early."""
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

    # Enriched book_title may describe another edition/language. Always inspect
    # the original torrent title as well.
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

    series_name = getattr(book, "series_name", None)
    requested_volume = getattr(book, "series_position", None)
    expected_volume = _num(requested_volume) if requested_volume is not None else None
    actual_volume = _volume_from_title(" ".join(candidate_titles), str(series_name or ""))

    # A clearly different numbered volume is never a substitute.
    if expected_volume is not None and actual_volume is not None and actual_volume != expected_volume:
        return False

    series_tokens = _title_tokens(series_name) if series_name else []
    if (
        series_tokens
        and expected_volume is not None
        and actual_volume == expected_volume
        and any(_contains_title(offered, series_tokens) for offered in offered_titles)
    ):
        return True

    author_tokens = _author_tokens(book)
    for wanted in wanted_titles:
        if any(_contains_title(offered, wanted) for offered in offered_titles):
            significant = [token for token in wanted if token not in _COMMON_TITLE_WORDS]
            return True

        significant = [token for token in wanted if token not in _COMMON_TITLE_WORDS]
        if not significant:
            significant = wanted
        if not significant:
            continue

        best_overlap = max(_title_match_strength(offered, wanted) for offered in offered_titles)
        # Sonarr/Radarr-style token matching: allow punctuation and word-order
        # differences, but require multiple meaningful title words.
        required = 1 if len(significant) == 1 else max(2, (len(significant) + 1) // 2)
        if best_overlap >= required:
            if len(significant) == 1 and not _release_has_author(release, author_tokens):
                continue
            return True

    # A series title alone is not enough: only the requested numbered volume is.
    if series_tokens and requested_volume is not None:
        if any(_contains_title(offered, series_tokens) for offered in offered_titles):
            return actual_volume is not None and actual_volume == expected_volume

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
            int(char) * (1 if index % 2 == 0 else 3)
            for index, char in enumerate(prefix)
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
    release_isbns = {
        isbn for value in release_isbn_values if (isbn := _normalized_isbn(value))
    }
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

    if (
        expected_volume is not None
        and actual_volume is not None
        and actual_volume != expected_volume
    ):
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
    if requested_author and explicit_author:
        wanted_author_tokens = _text(requested_author).split()
        actual_author_tokens = _text(explicit_author).split()
        if wanted_author_tokens and not all(
            token in actual_author_tokens for token in wanted_author_tokens
        ):
            return ReleaseIdentity(
                IdentityStatus.REJECTED,
                f"Auteur différent : {explicit_author}",
            )

    missing: list[str] = []
    if requested_author and not release_author_matches_book(release, book):
        # No explicit conflicting author: absence of author evidence is not a
        # rejection. The quality profile may still score other known fields.
        missing.append("auteur non vérifié")
    if expected_volume is not None and actual_volume is None:
        missing.append(f"tome {expected_volume:g} non vérifié")

    if missing:
        return ReleaseIdentity(IdentityStatus.UNCERTAIN, " ; ".join(missing).capitalize())

    return ReleaseIdentity(IdentityStatus.IDENTIFIED)
