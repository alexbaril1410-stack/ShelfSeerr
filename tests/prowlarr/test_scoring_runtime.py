from dataclasses import replace
from types import SimpleNamespace

from shelfmark.release_sources import Release
from shelfmark.release_sources.prowlarr.scoring_config_store import default_scoring_configuration
from shelfmark.release_sources.prowlarr.scoring_runtime import apply_scoring_v2
from shelfmark.release_sources.prowlarr.source import ProwlarrSource


def _book():
    return SimpleNamespace(
        title="Dune",
        search_title="Dune",
        search_author="Frank Herbert",
        authors=["Frank Herbert"],
        series_name=None,
        series_position=None,
    )


def _release(title="Dune - Frank Herbert"):
    return Release(
        source="prowlarr",
        source_id=title,
        title=title,
        format="epub",
        language="fr",
        extra={"author": "Frank Herbert"},
    )


def test_live_scoring_uses_the_enabled_v2_profile_and_attaches_scores():
    release = _release()
    results = apply_scoring_v2(
        [release], _book(), "ebook", configuration=default_scoring_configuration()
    )
    assert results == [release]
    assert release.extra["custom_score"] > 0
    assert release.extra["custom_score"] == release.extra["custom_score_known"]
    assert release.extra["custom_score_profile"] == "ebook-equilibre"
    assert release.extra["custom_score_profile_name"]
    assert release.extra["custom_score_breakdown"]
    assert all(
        "state" in item and "configured_score" in item
        for item in release.extra["custom_score_breakdown"]
    )


def test_unknown_negative_format_does_not_apply_its_penalty_to_live_score():
    release = _release()
    results = apply_scoring_v2(
        [release], _book(), "ebook", configuration=default_scoring_configuration()
    )
    assert results == [release]
    # The release earns 215 known points for its language and EPUB format.
    # The unknown multi-volume condition may still contribute -500, so the
    # conservative lower bound is 215 - 500 = -285. That possible penalty
    # must not be applied to the live/known score.
    assert release.extra["custom_score"] == 215
    assert release.extra["custom_score_minimum"] == -285
    assert release.extra["custom_score_maximum"] >= release.extra["custom_score"]
    bundle_rule = next(
        item
        for item in release.extra["custom_score_breakdown"]
        if item["name"] == "Compilation de plusieurs tomes"
    )
    assert bundle_rule["state"] == "unknown"
    assert bundle_rule["configured_score"] == -500
    assert bundle_rule["score"] == 0
    assert bundle_rule["evaluation"]["tree"]


def test_live_scoring_keeps_uncertain_results_that_may_meet_minimum():
    config = default_scoring_configuration()
    config = replace(
        config,
        profiles=tuple(
            replace(item, minimum_score=300) if item.id == "ebook-equilibre" else item
            for item in config.profiles
        ),
    )
    release = _release()
    results = apply_scoring_v2([release], _book(), "ebook", configuration=config)
    assert results == [release]
    assert release.extra["custom_score"] < 300
    assert release.extra["custom_score_maximum"] >= 300


def test_no_active_v2_profile_keeps_results_visible_without_scoring_them():
    config = default_scoring_configuration()
    config = replace(
        config, profiles=tuple(replace(item, enabled=False) for item in config.profiles)
    )
    release = _release()
    assert apply_scoring_v2([release], _book(), "ebook", configuration=config) == [release]
    assert release.extra["custom_score"] == 0


def test_scoring_infers_metadata_from_plain_prowlarr_torrent_title():
    release = Release(
        source="prowlarr",
        source_id="plain-indexer-1",
        title="Dune - Frank Herbert [FR] EPUB",
        format=None,
        language=None,
        extra={"torrent_title": "Dune - Frank Herbert [FR] EPUB"},
    )

    results = apply_scoring_v2(
        [release], _book(), "ebook", configuration=default_scoring_configuration()
    )

    assert results == [release]
    assert release.extra["custom_score"] == 215
    assert release.extra["custom_score"] > 0


def test_hunger_games_volume_suffix_receives_title_and_volume_points():
    book = SimpleNamespace(
        title="Hunger Games - Tome 1",
        search_title="Hunger Games - Tome 1",
        search_author="Suzanne Collins",
        authors=["Suzanne Collins"],
        series_name="Hunger Games",
        series_position=1,
    )
    title = "Hunger.Games.1.Suzanne.Collins.FR.MP3.128kbps-NOTAG"
    release = Release(
        source="prowlarr",
        source_id="hunger-games-1",
        title=title,
        format="mp3",
        language="fr",
        extra={"torrent_title": title, "author": "Suzanne Collins"},
    )

    results = apply_scoring_v2(
        [release], book, "audiobook", configuration=default_scoring_configuration()
    )

    assert results == [release]
    assert release.extra["custom_score"] == 325
    breakdown = {item["name"]: item for item in release.extra["custom_score_breakdown"]}
    assert breakdown["Titre correspondant"]["state"] == "match"
    assert breakdown["Titre correspondant"]["score"] == 90
    assert breakdown["Tome demandé"]["state"] == "match"
    assert breakdown["Tome demandé"]["score"] == 120


def test_scoring_penalises_an_explicit_multi_volume_bundle():
    release = Release(
        source="prowlarr",
        source_id="bundle-1",
        title="Dune - Frank Herbert - Intégrale tomes 1 à 3 EPUB FR",
        format=None,
        language=None,
        extra={
            "torrent_title": "Dune - Frank Herbert - Intégrale tomes 1 à 3 EPUB FR",
        },
    )

    results = apply_scoring_v2(
        [release], _book(), "ebook", configuration=default_scoring_configuration()
    )

    assert results == []
    assert release.extra["custom_score"] == -285


def test_rejected_identity_stays_visible_without_any_score():
    config = default_scoring_configuration()
    release = _release()
    release.extra["identity_status"] = "rejected"
    release.extra["identity_warnings"] = ["Auteur différent"]

    results = apply_scoring_v2([release], _book(), "ebook", configuration=config)

    assert results == [release]
    assert "custom_score" not in release.extra
    assert "custom_score_known" not in release.extra


def test_uncertain_identity_receives_normal_quality_score():
    config = default_scoring_configuration()
    release = _release()
    release.extra["identity_status"] = "uncertain"
    release.extra["identity_warnings"] = ["Auteur non vérifié"]

    results = apply_scoring_v2([release], _book(), "ebook", configuration=config)

    assert results == [release]
    assert release.extra["custom_score"] > 0


def test_prowlarr_grid_template_matches_the_rendered_column_order(monkeypatch):
    source = ProwlarrSource()
    monkeypatch.setattr(source, "_get_client", lambda: None)
    monkeypatch.setattr(
        "shelfmark.release_sources.prowlarr.source._get_mam_session_id",
        lambda: None,
    )
    config = source.get_column_config()
    keys = [column.key for column in config.columns]

    assert keys.index("indexer") < keys.index("extra.custom_score")
    assert keys.index("extra.custom_score") < keys.index("extra.identity_warnings")
    assert "minmax(140px,1fr) 64px minmax(160px,1.5fr)" in config.grid_template
