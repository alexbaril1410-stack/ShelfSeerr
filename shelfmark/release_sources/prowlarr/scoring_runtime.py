"""Apply the configured V2 profile to live Prowlarr search results."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from shelfmark.release_sources.prowlarr.scoring_config_store import load_scoring_configuration
from shelfmark.release_sources.prowlarr.scoring_evaluator import (
    build_book_context,
    build_release_metadata,
)
from shelfmark.release_sources.prowlarr.scoring_profiles import score_release

if TYPE_CHECKING:
    from shelfmark.release_sources.prowlarr.scoring_models import ScoringConfiguration


def _condition_to_dict(node: Any) -> dict[str, Any]:
    """Serialize one evaluated condition for the release score tooltip."""
    return {
        "state": node.state.value,
        "field": node.field,
        "operator": node.operator,
        "actual": node.actual,
        "expected": node.expected,
        "required": node.required,
        "children": [_condition_to_dict(child) for child in node.children],
    }


def _evaluation_to_dict(evaluation: Any) -> dict[str, Any]:
    """Keep the evaluator's explanation alongside each live score contribution."""
    return {
        "state": evaluation.state.value,
        "tree": _condition_to_dict(evaluation.tree),
        "required_failures": list(evaluation.required_failures),
        "required_unknown": list(evaluation.required_unknown),
    }


def _breakdown_to_dict(entry: Any) -> dict[str, Any]:
    return {
        "name": entry.format_name,
        "score": entry.contribution,
        "configured_score": entry.configured_score,
        "state": entry.state.value if entry.state is not None else None,
        "skipped_reason": entry.skipped_reason,
        "evaluation": _evaluation_to_dict(entry.evaluation) if entry.evaluation else None,
    }


def apply_scoring_v2(
    releases: list[Any],
    book: Any,
    content_type: str,
    *,
    configuration: ScoringConfiguration | None = None,
) -> list[Any]:
    """Score and conservatively filter results using the one active V2 profile.

    The displayed/ranking score is the known subtotal. Possible negative
    contributions from UNKNOWN metadata must not be applied as real penalties.
    Unknown metadata never causes a result to be hidden unless even its maximum
    possible score is below the profile minimum.
    """
    if content_type not in ("ebook", "audiobook"):
        return releases
    config = configuration or load_scoring_configuration()
    profile = next(
        (item for item in config.profiles if item.content_type == content_type and item.enabled),
        None,
    )
    if profile is None:
        for release in releases:
            if release.extra.get("identity_status") == "rejected":
                for key in (
                    "custom_score",
                    "custom_score_known",
                    "custom_score_minimum",
                    "custom_score_maximum",
                    "custom_score_profile",
                    "custom_score_breakdown",
                    "custom_score_profile_name",
                    "custom_score_minimum_required",
                    "custom_score_target",
                    "custom_score_decision",
                ):
                    release.extra.pop(key, None)
                continue
            release.extra["custom_score"] = 0
        return releases

    context = build_book_context(book)
    eligible: list[Any] = []
    for release in releases:
        if release.extra.get("identity_status") == "rejected":
            # Keep rejected releases visible for transparency, but never assign
            # them a misleading quality score.
            for key in (
                "custom_score",
                "custom_score_known",
                "custom_score_minimum",
                "custom_score_maximum",
                "custom_score_profile",
                "custom_score_breakdown",
                "custom_score_profile_name",
                "custom_score_minimum_required",
                "custom_score_target",
                "custom_score_decision",
            ):
                release.extra.pop(key, None)
            eligible.append(release)
            continue
        result = score_release(
            config, profile.id, build_release_metadata(release, context), context
        )
        # UNKNOWN is not a mismatch: only MATCH/NO_MATCH may affect the
        # effective score. In particular, an unknown negative criterion such
        # as "multi-volume bundle" must not apply its -500 penalty.
        release.extra["custom_score"] = result.known_score
        release.extra["custom_score_known"] = result.known_score
        release.extra["custom_score_minimum"] = result.minimum_possible_score
        release.extra["custom_score_maximum"] = result.maximum_possible_score
        release.extra["custom_score_profile"] = profile.id
        release.extra["custom_score_profile_name"] = result.profile_name
        release.extra["custom_score_minimum_required"] = result.minimum_score
        release.extra["custom_score_target"] = result.target_score
        release.extra["custom_score_decision"] = result.decision.value
        release.extra["custom_score_breakdown"] = [
            _breakdown_to_dict(entry) for entry in result.breakdown
        ]
        if (
            result.maximum_possible_score >= profile.minimum_score
            or release.extra.get("identity_status") == "uncertain"
        ):
            # Uncertain identity is still a useful, scoreable search result.
            # Keep it visible even when the profile's minimum would otherwise
            # hide it; the score and warning let the user judge the trade-off.
            eligible.append(release)
    return eligible
