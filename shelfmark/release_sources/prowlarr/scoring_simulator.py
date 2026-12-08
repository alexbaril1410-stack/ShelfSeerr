"""Read-only scoring simulator for comparing profiles on one release."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from shelfmark.release_sources.prowlarr.scoring_evaluator import (
    build_release_metadata,
)
from shelfmark.release_sources.prowlarr.scoring_models import (
    ContentType,
    ScoringConfiguration,
    validate_configuration,
)
from shelfmark.release_sources.prowlarr.scoring_profiles import (
    ProfileScoreResult,
    score_release,
)


@dataclass(frozen=True)
class ProfileSimulation:
    """One profile's result, including whether it is enabled for live use."""

    enabled: bool
    result: ProfileScoreResult


@dataclass(frozen=True)
class ReleaseSimulation:
    """Read-only comparison of all selected profiles for a release."""

    content_type: ContentType
    metadata: Mapping[str, Any]
    profiles: tuple[ProfileSimulation, ...]

    @property
    def recommended_profile_id(self) -> str | None:
        """Best enabled profile result that is definitely eligible.

        The simulator does not choose a release or trigger a download. This is
        only a convenient comparison hint; profile scores are not comparable
        across different profile policies in production.
        """
        candidates = [
            item.result for item in self.profiles
            if item.enabled and item.result.is_definitely_eligible
        ]
        if not candidates:
            return None
        return max(candidates, key=lambda item: item.known_score).profile_id


def _evaluation_to_dict(evaluation: Any) -> dict[str, Any]:
    return {
        "state": evaluation.state.value,
        "tree": _condition_to_dict(evaluation.tree),
        "required_failures": list(evaluation.required_failures),
        "required_unknown": list(evaluation.required_unknown),
    }


def _condition_to_dict(node: Any) -> dict[str, Any]:
    return {
        "state": node.state.value,
        "path": node.path,
        "field": node.field,
        "operator": node.operator,
        "actual": node.actual,
        "expected": node.expected,
        "required": node.required,
        "children": [_condition_to_dict(child) for child in node.children],
    }


def simulation_to_dict(simulation: ReleaseSimulation) -> dict[str, Any]:
    """Convert the simulator result into a JSON-compatible structure."""
    return {
        "content_type": simulation.content_type,
        "metadata": dict(simulation.metadata),
        "recommended_profile_id": simulation.recommended_profile_id,
        "profiles": [
            {
                "profile_id": item.result.profile_id,
                "profile_name": item.result.profile_name,
                "enabled": item.enabled,
                "known_score": item.result.known_score,
                "minimum_possible_score": item.result.minimum_possible_score,
                "maximum_possible_score": item.result.maximum_possible_score,
                "minimum_score": item.result.minimum_score,
                "target_score": item.result.target_score,
                "minimum_improvement": item.result.minimum_improvement,
                "current_score": item.result.current_score,
                "minimum_improvement_delta": item.result.minimum_improvement_delta,
                "maximum_improvement_delta": item.result.maximum_improvement_delta,
                "decision": item.result.decision.value,
                "breakdown": [
                    {
                        "format_id": entry.format_id,
                        "format_name": entry.format_name,
                        "state": entry.state.value if entry.state else None,
                        "configured_score": entry.configured_score,
                        "contribution": entry.contribution,
                        "skipped_reason": entry.skipped_reason,
                        "evaluation": (
                            _evaluation_to_dict(entry.evaluation)
                            if entry.evaluation else None
                        ),
                    }
                    for entry in item.result.breakdown
                ],
            }
            for item in simulation.profiles
        ],
    }


def simulate_release(
    configuration: ScoringConfiguration,
    content_type: ContentType,
    metadata: Mapping[str, Any],
    context: Mapping[str, Any] | None = None,
    current_scores: Mapping[str, int] | None = None,
    profile_ids: tuple[str, ...] | None = None,
) -> ReleaseSimulation:
    """Compare selected profiles without saving settings or affecting downloads.

    Disabled profiles are deliberately included in simulation so users can
    preview starter profiles before enabling them for live ranking.
    """
    validate_configuration(configuration)
    selected = set(profile_ids) if profile_ids is not None else None
    known_ids = {profile.id for profile in configuration.profiles}
    if selected is not None:
        unknown = selected - known_ids
        if unknown:
            raise ValueError(f"unknown scoring profile(s): {', '.join(sorted(unknown))}")

    scores = current_scores or {}
    profiles = []
    for profile in configuration.profiles:
        if profile.content_type != content_type:
            continue
        if selected is not None and profile.id not in selected:
            continue
        result = score_release(
            configuration,
            profile.id,
            metadata,
            context,
            scores.get(profile.id),
            allow_disabled=True,
        )
        profiles.append(ProfileSimulation(enabled=profile.enabled, result=result))

    return ReleaseSimulation(
        content_type=content_type,
        metadata=dict(metadata),
        profiles=tuple(profiles),
    )


def simulate_release_object(
    configuration: ScoringConfiguration,
    content_type: ContentType,
    release: Any,
    context: Mapping[str, Any] | None = None,
    current_scores: Mapping[str, int] | None = None,
    profile_ids: tuple[str, ...] | None = None,
) -> ReleaseSimulation:
    """Convenience adapter for a Release-like object from the source layer."""
    return simulate_release(
        configuration=configuration,
        content_type=content_type,
        metadata=build_release_metadata(release),
        context=context,
        current_scores=current_scores,
        profile_ids=profile_ids,
    )
