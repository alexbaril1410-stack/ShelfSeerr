"""Tri-state evaluator for Prowlarr custom formats and title-derived release metadata.

Missing keys mean unavailable metadata (UNKNOWN); an explicit None or empty value
means the source knows the field is missing.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Mapping

from shelfmark.release_sources.prowlarr.scoring_models import Condition, ConditionGroup


class MatchState(StrEnum):
    MATCH = "match"
    NO_MATCH = "no_match"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class ConditionEvaluation:
    """One node of the evaluation tree, retained for the future simulator."""

    state: MatchState
    path: str
    field: str | None = None
    operator: str | None = None
    actual: Any = None
    expected: Any = None
    required: bool = False
    children: tuple[ConditionEvaluation, ...] = ()


@dataclass(frozen=True)
class EvaluationResult:
    """Effective result plus explicit required-condition diagnostics."""

    state: MatchState
    tree: ConditionEvaluation
    required_failures: tuple[str, ...] = ()
    required_unknown: tuple[str, ...] = ()


_PLACEHOLDER = re.compile(r"^{{\s*([a-z_][a-z0-9_]*)\s*}}$", re.IGNORECASE)
_NUMERIC_OPERATORS = {
    "greater_than",
    "greater_or_equal",
    "less_than",
    "less_or_equal",
}


def _is_missing(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _resolve_expected(value: Any, context: Mapping[str, Any]) -> tuple[Any, bool]:
    if isinstance(value, str):
        match = _PLACEHOLDER.fullmatch(value)
        if match:
            key = match.group(1)
            if key not in context or _is_missing(context[key]):
                return None, False
            return context[key], True
    return value, True


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(str(value).replace(",", "."))
    except TypeError, ValueError:
        return None


def _compare(actual: Any, operator: str, expected: Any) -> MatchState:
    if operator == "exists":
        return MatchState.NO_MATCH if _is_missing(actual) else MatchState.MATCH
    if operator == "missing":
        return MatchState.MATCH if _is_missing(actual) else MatchState.NO_MATCH

    if operator in _NUMERIC_OPERATORS:
        left, right = _number(actual), _number(expected)
        if left is None or right is None:
            return MatchState.NO_MATCH
        comparisons = {
            "greater_than": left > right,
            "greater_or_equal": left >= right,
            "less_than": left < right,
            "less_or_equal": left <= right,
        }
        return MatchState.MATCH if comparisons[operator] else MatchState.NO_MATCH

    actual_text = str(actual).casefold()
    expected_text = str(expected).casefold()
    if operator == "equals":
        matched = actual_text == expected_text
    elif operator == "not_equals":
        matched = actual_text != expected_text
    elif operator == "contains":
        matched = _normalise_release_text(expected) in _normalise_release_text(actual)
    elif operator == "not_contains":
        matched = _normalise_release_text(expected) not in _normalise_release_text(actual)
    elif operator == "regex":
        try:
            matched = re.search(str(expected), str(actual), re.IGNORECASE) is not None
        except re.error:
            return MatchState.NO_MATCH
    else:
        return MatchState.NO_MATCH
    return MatchState.MATCH if matched else MatchState.NO_MATCH


def _evaluate_node(
    node: Condition | ConditionGroup,
    metadata: Mapping[str, Any],
    context: Mapping[str, Any],
    path: str,
) -> tuple[ConditionEvaluation, list[str], list[str]]:
    if isinstance(node, ConditionGroup):
        child_results = [
            _evaluate_node(child, metadata, context, f"{path}.conditions[{index}]")
            for index, child in enumerate(node.conditions)
        ]
        children = tuple(item[0] for item in child_results)
        states = [child.state for child in children]
        if node.operator == "all":
            state = (
                MatchState.NO_MATCH
                if MatchState.NO_MATCH in states
                else MatchState.UNKNOWN
                if MatchState.UNKNOWN in states
                else MatchState.MATCH
            )
        else:
            state = (
                MatchState.MATCH
                if MatchState.MATCH in states
                else MatchState.UNKNOWN
                if MatchState.UNKNOWN in states
                else MatchState.NO_MATCH
            )
        failures = [path for _, failed, _ in child_results for path in failed]
        unknown = [path for _, _, pending in child_results for path in pending]
        if failures:
            state = MatchState.NO_MATCH
        elif unknown and state == MatchState.MATCH:
            state = MatchState.UNKNOWN
        return (
            ConditionEvaluation(state=state, path=path, children=children),
            failures,
            unknown,
        )

    # An absent key means the provider did not supply this metadata. An explicit
    # None/empty value is a known absence and can therefore satisfy "missing".
    if node.field not in metadata:
        state, actual = MatchState.UNKNOWN, None
    else:
        actual = metadata[node.field]
        expected, resolved = _resolve_expected(node.value, context)
        if not resolved:
            state = MatchState.UNKNOWN
        elif _is_missing(actual) and node.operator not in ("exists", "missing"):
            state = MatchState.NO_MATCH
        else:
            state = _compare(actual, node.operator, expected)

    if node.negate:
        if state == MatchState.MATCH:
            state = MatchState.NO_MATCH
        elif state == MatchState.NO_MATCH:
            state = MatchState.MATCH

    failures = [path] if node.required and state == MatchState.NO_MATCH else []
    unknown = [path] if node.required and state == MatchState.UNKNOWN else []
    return (
        ConditionEvaluation(
            state=state,
            path=path,
            field=node.field,
            operator=node.operator,
            actual=actual,
            expected=node.value,
            required=node.required,
        ),
        failures,
        unknown,
    )


def evaluate_conditions(
    conditions: Condition | ConditionGroup,
    metadata: Mapping[str, Any],
    context: Mapping[str, Any] | None = None,
) -> EvaluationResult:
    """Evaluate a condition tree with three-valued logic and required constraints.

    A required condition that is false forces NO_MATCH. A required condition that
    is unknown prevents a positive MATCH, but does not override an already-false
    group. Negation never turns UNKNOWN into a known result.
    """
    tree, failures, unknown = _evaluate_node(conditions, metadata, context or {}, "conditions")
    return EvaluationResult(
        state=tree.state,
        tree=tree,
        required_failures=tuple(failures),
        required_unknown=tuple(unknown),
    )


def _normalise_release_text(value: Any) -> str:
    """Normalise punctuation and accents for conservative title-token matching."""
    import unicodedata

    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(char for char in text if not unicodedata.combining(char))
    return re.sub(r"[^a-z0-9]+", " ", text.casefold()).strip()


def _author_present_in_title(author: object, title: str) -> bool:
    requested = _normalise_release_text(author).split()
    if not requested:
        return False
    offered = _normalise_release_text(title).split()
    width = len(requested)
    if any(
        offered[index : index + width] == requested for index in range(len(offered) - width + 1)
    ):
        return True
    compact = "".join(offered)
    return any(
        candidate in compact for candidate in ("".join(requested), "".join(reversed(requested)))
    )


def build_release_metadata(
    release: Any,
    context: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Infer scoreable properties from the torrent title, not Torznab metadata.

    Prowlarr indexers commonly expose only a release title. A missing signal stays
    UNKNOWN; only explicit title markers are promoted to known metadata.
    """
    extra = getattr(release, "extra", None)
    extra = extra if isinstance(extra, Mapping) else {}
    torrent_title = str(
        extra.get("torrent_title") or extra.get("raw_title") or getattr(release, "title", "") or ""
    )
    title_normalised = _normalise_release_text(torrent_title)
    metadata: dict[str, Any] = {"title": torrent_title} if torrent_title else {}

    # Compare requested author/series against the raw title. Do not expect Prowlarr
    # to return structured author or series fields for ordinary Torznab indexers.
    context = context or {}
    author = extra.get("author")
    if (
        not author
        and context.get("book_author")
        and _author_present_in_title(context["book_author"], torrent_title)
    ):
        author = str(context["book_author"])
    if author:
        metadata["author"] = author

    series = extra.get("series_name") or extra.get("series")
    if not series and context.get("series_name"):
        requested_series = _normalise_release_text(context["series_name"])
        if requested_series and requested_series in title_normalised:
            series = str(context["series_name"])
    if series:
        metadata["series"] = series

    # Trust explicit fields when available; otherwise recognise unambiguous
    # format tokens/extensions in the release title.
    detected_format = getattr(release, "format", None)
    if not detected_format:
        format_match = re.search(
            r"(?i)(?<![a-z0-9])(epub3?|pdf|mobi|azw3|azw|cbz|cbr|mp3|m4b|flac|aac|opus|ogg)(?![a-z0-9])",
            torrent_title,
        )
        if format_match:
            detected_format = format_match.group(1).lower()
    if detected_format:
        metadata["format"] = str(detected_format).lower()

    language = getattr(release, "language", None)
    if not language:
        if re.search(
            r"(?i)(?<![a-z0-9])(true\s*french|french|français|francais|fra|fr)(?![a-z0-9])",
            torrent_title,
        ):
            language = "fr"
        elif re.search(r"(?i)(?<![a-z0-9])(english|eng)(?![a-z0-9])", torrent_title):
            language = "en"
    if language:
        metadata["language"] = str(language).lower()

    volume = extra.get("volume") or extra.get("series_position")
    bundle = extra.get("multi_volume_bundle")
    if volume is None:
        volume_match = re.search(
            r"(?i)\b(?:tome|tom[eé]|t|vol(?:ume)?|book|livre)\s*[-_.# ]?0*(\d{1,3})(?:\.(\d{1,2}))?(?!\d)",
            torrent_title,
        )
        if volume_match:
            volume = (
                float(f"{int(volume_match.group(1))}.{volume_match.group(2)}")
                if volume_match.group(2)
                else int(volume_match.group(1))
            )

    range_match = re.search(
        r"(?i)\b(?:tomes?|t|volumes?|vol)\s*[-_.# ]?0*(\d{1,3})[\s._]*(?:à|a|-|–|—)[\s._]*(?:tomes?|t|volumes?|vol)?\s*[-_.# ]?0*(\d{1,3})\b",
        torrent_title,
    )
    if range_match:
        first_volume, last_volume = int(range_match.group(1)), int(range_match.group(2))
        bundle = True
        requested_volume = context.get("requested_volume")
        try:
            requested_number = float(requested_volume) if requested_volume is not None else None
        except TypeError, ValueError:
            requested_number = None
        if requested_number is not None and first_volume <= requested_number <= last_volume:
            volume = requested_number
        elif volume is None:
            volume = first_volume

    marker_matches = re.findall(
        r"(?i)\b(?:tome|tom[eé]|t|vol(?:ume)?)\s*[-_.# ]?0*(\d{1,3})(?!\d)",
        torrent_title,
    )
    marker_numbers = [int(value) for value in marker_matches]
    if len(marker_numbers) > 1:
        bundle = True
        requested_volume = context.get("requested_volume")
        try:
            requested_number = float(requested_volume) if requested_volume is not None else None
        except TypeError, ValueError:
            requested_number = None
        if requested_number is not None and min(marker_numbers) <= requested_number <= max(
            marker_numbers
        ):
            volume = requested_number
        elif volume is None:
            volume = marker_numbers[0]

    if volume is None and context.get("requested_volume") is not None:
        requested_title = _normalise_release_text(context.get("book_title"))
        requested_series = _normalise_release_text(context.get("series_name"))
        if (
            requested_title
            and requested_title == requested_series
            and _author_present_in_title(context.get("book_author"), torrent_title)
        ):
            volume = context["requested_volume"]

    if volume is not None:
        metadata["volume"] = volume

    if bundle is None:
        bundle = bool(
            re.search(
                r"(?i)(?:\bint[eé]grale\b|\bomnibus\b|\bcycle\b|\bsaga\s+(?:compl[eè]te|int[eé]grale)\b|\bcollection\b|\bcomplete\s+collection\b|"
                r"\bcollection\s+compl[eè]te\b|\bcoffret\b|\bbundle\b|\bpack\s+(?:tomes?|volumes?)\b)",
                torrent_title,
            )
        )
    # Absence of a bundle marker is UNKNOWN, not an explicit negative.
    # Preserve a false value only when the source supplied it deliberately.
    if bundle or ("multi_volume_bundle" in extra and extra.get("multi_volume_bundle") is not None):
        metadata["multi_volume_bundle"] = bool(bundle)

    for field_name in ("codec", "sample_rate", "channels", "duration"):
        value = extra.get(field_name)
        if value is not None:
            metadata[field_name] = value
    bitrate = extra.get("bitrate_value", extra.get("bitrate"))
    if bitrate is not None:
        metadata["bitrate"] = bitrate

    indexer = getattr(release, "indexer", None)
    if indexer:
        metadata["indexer"] = indexer
    return metadata


def build_book_context(book: Any, requested_volume: Any = None) -> dict[str, Any]:
    """Build the supported dynamic values used by custom-format placeholders."""
    context: dict[str, Any] = {}
    author = getattr(book, "search_author", None)
    if not author:
        authors = getattr(book, "authors", None) or []
        author = ", ".join(str(item) for item in authors if item)
    if author:
        context["book_author"] = author
    title = getattr(book, "search_title", None) or getattr(book, "title", None)
    series_name = getattr(book, "series_name", None)
    if title and series_name:
        # Metadata providers often expose a volume as "Series - Tome 1",
        # while tracker releases use "Series.1.Author". When the requested
        # title is only the series name plus its volume suffix, score the
        # underlying work title and let the volume criterion score separately.
        base_title = re.sub(
            r"(?:[\s._-]+)(?:tome|tom[eé]|t|vol(?:ume)?)\.?[\s._-]*0*\d+(?:\.\d+)?\s*$",
            "",
            str(title),
            flags=re.IGNORECASE,
        ).strip(" ._-")
        if _normalise_release_text(base_title) == _normalise_release_text(series_name):
            title = series_name
    if title:
        context["book_title"] = title
    if series_name:
        context["series_name"] = series_name
    if requested_volume is None:
        requested_volume = getattr(book, "series_position", None)
    if requested_volume is not None:
        context["requested_volume"] = requested_volume
    return context
