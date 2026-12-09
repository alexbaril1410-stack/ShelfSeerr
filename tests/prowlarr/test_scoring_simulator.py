from types import SimpleNamespace

import pytest

from shelfmark.release_sources.prowlarr.scoring_config_store import default_scoring_configuration
from shelfmark.release_sources.prowlarr.scoring_models import (
    Condition,
    ConditionGroup,
    CustomFormat,
    ProfileFormatScore,
    ScoringConfiguration,
    ScoringProfile,
)
from shelfmark.release_sources.prowlarr.scoring_profiles import ScoreDecision
from shelfmark.release_sources.prowlarr.scoring_simulator import (
    simulate_release,
    simulate_release_object,
    simulation_to_dict,
)


def _configuration():
    formats = (
        CustomFormat(
            id="french",
            name="Langue française",
            content_types=("ebook",),
            conditions=ConditionGroup(
                conditions=(Condition(field="language", operator="equals", value="fr"),),
            ),
        ),
        CustomFormat(
            id="epub",
            name="Format EPUB",
            content_types=("ebook",),
            conditions=ConditionGroup(
                conditions=(Condition(field="format", operator="equals", value="epub"),),
            ),
        ),
    )
    return ScoringConfiguration(
        custom_formats=formats,
        profiles=(
            ScoringProfile(
                id="balanced",
                name="Équilibré",
                content_type="ebook",
                enabled=True,
                format_scores=(
                    ProfileFormatScore(format_id="french", score=50),
                    ProfileFormatScore(format_id="epub", score=20),
                ),
                minimum_score=30,
                target_score=60,
                minimum_improvement=10,
            ),
            ScoringProfile(
                id="strict",
                name="Exigeant",
                content_type="ebook",
                enabled=False,
                format_scores=(
                    ProfileFormatScore(format_id="french", score=100),
                    ProfileFormatScore(format_id="epub", score=80),
                ),
                minimum_score=100,
                target_score=150,
                minimum_improvement=25,
            ),
            ScoringProfile(
                id="audio",
                name="Audio",
                content_type="audiobook",
                enabled=True,
                format_scores=(),
            ),
        ),
    )


def test_simulator_compares_all_profiles_for_one_content_type():
    result = simulate_release(
        _configuration(),
        "ebook",
        {"language": "fr", "format": "epub"},
    )

    assert [item.result.profile_id for item in result.profiles] == ["balanced", "strict"]
    assert [item.result.known_score for item in result.profiles] == [70, 180]
    assert [item.enabled for item in result.profiles] == [True, False]
    assert result.profiles[0].result.decision == ScoreDecision.TARGET_REACHED
    assert result.profiles[1].result.decision == ScoreDecision.TARGET_REACHED


def test_simulator_can_preview_disabled_default_profiles():
    configuration = default_scoring_configuration()

    result = simulate_release(
        configuration,
        "ebook",
        {"language": "fr", "format": "epub"},
    )

    assert len(result.profiles) == 4
    assert [item.result.profile_id for item in result.profiles] == [
        "ebook-equilibre",
        "ebook-exigeant",
        "ebook-souple",
        "ebook-personnalise",
    ]
    assert [item.enabled for item in result.profiles] == [True, False, False, False]
    # The simulator must evaluate disabled presets as previews without
    # activating them for live ranking.
    assert [item.result.known_score > 0 for item in result.profiles] == [
        True,
        True,
        True,
        False,
    ]


def test_simulator_filters_selected_profiles_and_rejects_unknown_ids():
    result = simulate_release(
        _configuration(),
        "ebook",
        {"language": "fr"},
        profile_ids=("strict",),
    )

    assert [item.result.profile_id for item in result.profiles] == ["strict"]

    with pytest.raises(ValueError, match="unknown scoring profile"):
        simulate_release(
            _configuration(),
            "ebook",
            {},
            profile_ids=("missing",),
        )


def test_simulator_uses_profile_specific_current_score_for_improvement():
    result = simulate_release(
        _configuration(),
        "ebook",
        {"language": "fr", "format": "epub"},
        current_scores={"balanced": 65, "strict": 170},
    )

    balanced, strict = result.profiles
    assert balanced.result.minimum_improvement_delta == 5
    assert balanced.result.decision == ScoreDecision.IMPROVEMENT_TOO_SMALL
    assert strict.result.minimum_improvement_delta == 10
    assert strict.result.decision == ScoreDecision.IMPROVEMENT_TOO_SMALL


def test_simulator_serializes_detailed_breakdown_to_json_compatible_data():
    result = simulate_release(
        _configuration(),
        "ebook",
        {"language": "fr"},
    )

    payload = simulation_to_dict(result)

    assert payload["content_type"] == "ebook"
    assert payload["profiles"][0]["breakdown"][0]["state"] == "match"
    assert payload["profiles"][0]["breakdown"][1]["state"] == "unknown"
    assert payload["profiles"][0]["breakdown"][1]["evaluation"]["tree"]["field"] is None
    assert (
        payload["profiles"][0]["breakdown"][1]["evaluation"]["tree"]["children"][0]["field"]
        == "format"
    )


def test_release_object_adapter_maps_source_metadata_before_simulation():
    release = SimpleNamespace(
        title="Roman",
        format="epub",
        language="fr",
        indexer="Indexer",
        extra={"author": "Auteur"},
    )

    result = simulate_release_object(_configuration(), "ebook", release)

    assert result.metadata == {
        "title": "Roman",
        "format": "epub",
        "language": "fr",
        "indexer": "Indexer",
        "author": "Auteur",
    }
    assert result.profiles[0].result.known_score == 70


def test_release_object_adapter_uses_context_for_metadata_inference():
    title = "Roman - Ursula Le Guin [FR] EPUB"
    release = SimpleNamespace(
        title=title,
        format=None,
        language=None,
        indexer=None,
        extra={"torrent_title": title},
    )

    result = simulate_release_object(
        _configuration(),
        "ebook",
        release,
        context={"book_author": "Ursula Le Guin"},
    )

    assert result.metadata["author"] == "Ursula Le Guin"


def test_simulation_does_not_mutate_configuration_or_release_metadata():
    configuration = _configuration()
    metadata = {"language": "fr", "format": "epub"}
    before = dict(metadata)

    simulate_release(configuration, "ebook", metadata)

    assert metadata == before
    assert configuration == _configuration()


def test_no_profiles_for_content_type_returns_empty_comparison():
    configuration = _configuration()
    configuration = ScoringConfiguration(
        custom_formats=configuration.custom_formats,
        profiles=tuple(
            profile
            for profile in configuration.profiles
            if profile.content_type == "ebook"
        ),
    )

    result = simulate_release(configuration, "audiobook", {})

    assert result.profiles == ()
