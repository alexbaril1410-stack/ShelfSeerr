from types import SimpleNamespace

from shelfmark.release_sources import Release
from shelfmark.release_sources.prowlarr.scoring_comparison import compare_release_scoring
from shelfmark.release_sources.prowlarr.scoring_models import (
    Condition,
    ConditionGroup,
    CustomFormat,
    ProfileFormatScore,
    ScoringConfiguration,
    ScoringProfile,
)


def _configuration():
    custom_format = CustomFormat(
        id="epub-title",
        name="Titre Dune",
        content_types=("ebook",),
        conditions=ConditionGroup(
            conditions=(Condition(field="title", operator="contains", value="Dune"),),
        ),
    )
    profile = ScoringProfile(
        id="ebook-balanced",
        name="Équilibré",
        content_type="ebook",
        format_scores=(ProfileFormatScore(format_id="epub-title", score=120),),
        minimum_score=0,
        target_score=120,
    )
    return ScoringConfiguration(custom_formats=(custom_format,), profiles=(profile,))


def test_comparison_runs_both_engines_without_mutating_original_release(monkeypatch):
    release = Release(
        source="prowlarr",
        source_id="release-1",
        title="Dune - Frank Herbert EPUB",
        format="epub",
        language="fr",
        indexer="Tracker",
        extra={"author": "Frank Herbert", "custom_score": 17},
    )
    original_extra = dict(release.extra)
    book = SimpleNamespace(
        search_title="Dune",
        title="Dune",
        search_author="Frank Herbert",
        authors=["Frank Herbert"],
        series_name=None,
        series_position=None,
        language="fr",
    )

    def fake_legacy_score(candidate, _book, _content_type):
        candidate.extra["custom_score_breakdown"] = [{"name": "Ancien moteur"}]
        return 75

    monkeypatch.setattr(
        "shelfmark.release_sources.prowlarr.scoring_comparison.legacy_score_release",
        fake_legacy_score,
    )
    monkeypatch.setattr(
        "shelfmark.release_sources.prowlarr.scoring_comparison.legacy_minimum_score",
        lambda _content_type: 50,
    )

    result = compare_release_scoring(_configuration(), release, book, "ebook")

    assert result["live_engine"] == "legacy"
    assert result["v2_is_live"] is False
    assert result["legacy"]["score"] == 75
    assert result["legacy"]["passes_score_threshold"] is True
    assert result["legacy"]["title_matches_request"] is True
    assert result["v2"]["profiles"][0]["known_score"] == 120
    assert release.extra == original_extra


def test_comparison_can_select_specific_profiles(monkeypatch):
    release = Release(source="prowlarr", source_id="r2", title="Autre titre")
    book = SimpleNamespace(search_title="Autre titre", title="Autre titre")
    monkeypatch.setattr(
        "shelfmark.release_sources.prowlarr.scoring_comparison.legacy_score_release",
        lambda *_args: 0,
    )
    monkeypatch.setattr(
        "shelfmark.release_sources.prowlarr.scoring_comparison.legacy_minimum_score",
        lambda _content_type: 0,
    )

    configuration = _configuration()
    result = compare_release_scoring(
        configuration, release, book, "ebook", profile_ids=("ebook-balanced",)
    )

    assert [profile["profile_id"] for profile in result["v2"]["profiles"]] == [
        "ebook-balanced"
    ]


def test_comparison_rejects_unsupported_content_type():
    release = Release(source="prowlarr", source_id="r3", title="Titre")
    book = SimpleNamespace()

    try:
        compare_release_scoring(_configuration(), release, book, "magazine")
    except ValueError as exc:
        assert "Unsupported content type" in str(exc)
    else:
        raise AssertionError("Unsupported content type should be rejected")
