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
        if (
            result.maximum_possible_score >= profile.minimum_score
            or release.extra.get("identity_status") == "uncertain"
        ):
            # Uncertain identity is still a useful, scoreable search result.
            # Keep it visible even when the profile's minimum would otherwise
            # hide it; the score and warning let the user judge the trade-off.
            eligible.append(release)
    return eligible
