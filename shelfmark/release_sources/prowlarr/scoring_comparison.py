"""Read-only side-by-side comparison of legacy and v2 Prowlarr scoring.

This module is diagnostic only: it never changes the release or participates in
search filtering, sorting, or download selection.
"""

from __future__ import annotations

from copy import deepcopy
from typing import TYPE_CHECKING, Any

from shelfmark.release_sources.prowlarr.custom_scoring import minimum_score as legacy_minimum_score
from shelfmark.release_sources.prowlarr.custom_scoring import release_title_matches_book
from shelfmark.release_sources.prowlarr.custom_scoring import score_release as legacy_score_release
from shelfmark.release_sources.prowlarr.scoring_evaluator import (
    build_book_context,
    build_release_metadata,
)
from shelfmark.release_sources.prowlarr.scoring_simulator import (
    simulate_release,
    simulation_to_dict,
)

if TYPE_CHECKING:
    from shelfmark.release_sources import Release
    from shelfmark.release_sources.prowlarr.scoring_models import ContentType, ScoringConfiguration


def compare_release_scoring(
    configuration: ScoringConfiguration,
    release: Release,
    book: Any,
    content_type: ContentType,
    *,
    profile_ids: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """Compare both scoring systems against the same immutable release snapshot.

    The legacy scorer runs on a deep copy because it writes its score and breakdown
    into Release.extra. The original release is never modified. The comparison
    reports each engine's own threshold/decision separately; scores are not
    normalized or treated as directly interchangeable.
    """
    if content_type not in {"ebook", "audiobook"}:
        raise ValueError(f"Unsupported content type: {content_type}")

    legacy_release = deepcopy(release)
    legacy_score = legacy_score_release(legacy_release, book, content_type)
    legacy_threshold = legacy_minimum_score(content_type)

    metadata = build_release_metadata(release)
    context = build_book_context(book, getattr(book, "series_position", None))
    v2_simulation = simulate_release(
        configuration,
        content_type,
        metadata,
        context=context,
        profile_ids=profile_ids,
    )

    return {
        "comparison_version": 1,
        "live_engine": "legacy",
        "v2_is_live": False,
        "release": {
            "source": release.source,
            "source_id": release.source_id,
            "title": release.title,
            "indexer": release.indexer,
            "content_type": content_type,
        },
        "legacy": {
            "score": legacy_score,
            "minimum_score": legacy_threshold,
            "passes_score_threshold": legacy_score >= legacy_threshold,
            "title_matches_request": release_title_matches_book(release, book),
            "breakdown": deepcopy(legacy_release.extra.get("custom_score_breakdown", [])),
        },
        "v2": simulation_to_dict(v2_simulation),
        "interpretation": (
            "Les scores des deux moteurs ne sont pas directement comparables. "
            "Le moteur v2 est simulé uniquement et ne modifie ni le classement "
            "actif, ni les filtres, ni les téléchargements."
        ),
    }
