"""Apply the configured V2 profile to live Prowlarr search results."""

from __future__ import annotations

from typing import Any, TYPE_CHECKING, TYPE_CHECKING

from shelfmark.release_sources.prowlarr.scoring_config_store import load_scoring_configuration
from shelfmark.release_sources.prowlarr.scoring_evaluator import (
    build_book_context,
    build_release_metadata,
)
from shelfmark.release_sources.prowlarr.scoring_profiles import score_release

if TYPE_CHECKING:
    if TYPE_CHECKING:
    from shelfmark.release_sources.prowlarr.scoring_models import ContentType, ScoringConfiguration
def apply_scoring_v2(
    releases: list[Any],
    book: Any,
    content_type: str,
    *,
    configuration: ScoringConfiguration | None = None,
) -> list[Any]:
    """Score and conservatively filter results using the one active V2 profile.

    If no profile is enabled for this content type, results remain visible and
    retain their upstream order. Unknown metadata never causes a result to be
    hidden unless even its maximum possible score is below the profile minimum.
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
            release.extra["custom_score"] = 0
        return releases

    context = build_book_context(book)
    eligible: list[Any] = []
    for release in releases:
        result = score_release(config, profile.id, build_release_metadata(release), context)
        release.extra["custom_score"] = result.minimum_possible_score
        release.extra["custom_score_known"] = result.known_score
        release.extra["custom_score_maximum"] = result.maximum_possible_score
        release.extra["custom_score_profile"] = profile.id
        if result.maximum_possible_score >= profile.minimum_score:
            eligible.append(release)
    return eligible
