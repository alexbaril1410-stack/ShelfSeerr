from dataclasses import replace
from types import SimpleNamespace

from shelfmark.release_sources import Release
from shelfmark.release_sources.prowlarr.scoring_config_store import default_scoring_configuration
from shelfmark.release_sources.prowlarr.scoring_runtime import apply_scoring_v2


def _book():
    return SimpleNamespace(
        title="Dune", search_title="Dune", search_author="Frank Herbert",
        authors=["Frank Herbert"], series_name=None, series_position=None,
    )


def _release(title="Dune - Frank Herbert"):
    return Release(
        source="prowlarr", source_id=title, title=title, format="epub", language="fr",
        extra={"author": "Frank Herbert"},
    )


def test_live_scoring_uses_the_enabled_v2_profile_and_attaches_scores():
    release = _release()
    results = apply_scoring_v2([release], _book(), "ebook", configuration=default_scoring_configuration())
    assert results == [release]
    assert release.extra["custom_score"] > 0
    assert release.extra["custom_score_known"] > 0
    assert release.extra["custom_score_profile"] == "ebook-equilibre"


def test_live_scoring_keeps_uncertain_results_that_may_meet_minimum():
    config = default_scoring_configuration()
    config = replace(config, profiles=tuple(
        replace(item, minimum_score=100) if item.id == "ebook-equilibre" else item
        for item in config.profiles
    ))
    release = _release()
    results = apply_scoring_v2([release], _book(), "ebook", configuration=config)
    assert results == [release]
    assert release.extra["custom_score"] < 100
    assert release.extra["custom_score_maximum"] >= 100


def test_no_active_v2_profile_keeps_results_visible_without_scoring_them():
    config = default_scoring_configuration()
    config = replace(config, profiles=tuple(replace(item, enabled=False) for item in config.profiles))
    release = _release()
    assert apply_scoring_v2([release], _book(), "ebook", configuration=config) == [release]
    assert release.extra["custom_score"] == 0
