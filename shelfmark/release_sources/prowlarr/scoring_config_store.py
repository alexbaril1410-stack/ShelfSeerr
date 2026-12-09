"""Persistence helpers for the active custom release-scoring configuration."""

from __future__ import annotations

from typing import Any

from shelfmark.core.settings_registry import load_config_file, save_config_file
from shelfmark.release_sources.prowlarr.scoring_models import (
    Condition,
    ConditionGroup,
    ContentType,
    CustomFormat,
    ProfileFormatScore,
    ScoringConfiguration,
    ScoringProfile,
    configuration_from_dict,
    configuration_to_dict,
)

CONFIG_KEY = "SCORING_V2_CONFIG"


def default_scoring_configuration() -> ScoringConfiguration:
    """Return reusable starter formats and one active balanced profile per content type."""
    formats = (
        CustomFormat(
            id="language-french",
            name="Langue française",
            description="La version proposée est explicitement identifiée comme française.",
            content_types=("ebook", "audiobook"),
            conditions=ConditionGroup(
                conditions=(Condition(field="language", operator="equals", value="fr"),)
            ),
        ),
        CustomFormat(
            id="ebook-epub",
            name="Format EPUB",
            description="Le fichier proposé est au format EPUB.",
            content_types=("ebook",),
            conditions=ConditionGroup(
                conditions=(Condition(field="format", operator="equals", value="epub"),)
            ),
        ),
        CustomFormat(
            id="ebook-matching-author",
            name="Auteur correspondant",
            description="L'auteur du résultat correspond à celui du livre recherché.",
            content_types=("ebook", "audiobook"),
            conditions=ConditionGroup(
                conditions=(
                    Condition(field="author", operator="contains", value="{{book_author}}"),
                )
            ),
        ),
        CustomFormat(
            id="book-title-match",
            name="Titre correspondant",
            description="Le titre de la publication correspond au livre recherché.",
            content_types=("ebook", "audiobook"),
            conditions=ConditionGroup(
                conditions=(Condition(field="title", operator="contains", value="{{book_title}}"),)
            ),
        ),
        CustomFormat(
            id="series-match",
            name="Série correspondante",
            description="La publication appartient à la série recherchée.",
            content_types=("ebook", "audiobook"),
            conditions=ConditionGroup(
                conditions=(
                    Condition(field="series", operator="contains", value="{{series_name}}"),
                )
            ),
        ),
        CustomFormat(
            id="requested-volume",
            name="Tome demandé",
            description="Le résultat correspond au tome recherché.",
            content_types=("ebook", "audiobook"),
            conditions=ConditionGroup(
                conditions=(
                    Condition(
                        field="volume",
                        operator="equals",
                        value="{{requested_volume}}",
                        required=True,
                    ),
                )
            ),
        ),
        CustomFormat(
            id="multi-volume-bundle",
            name="Compilation de plusieurs tomes",
            description="Le résultat regroupe plusieurs tomes dans un seul fichier ou lot.",
            content_types=("ebook", "audiobook"),
            conditions=ConditionGroup(
                conditions=(Condition(field="multi_volume_bundle", operator="equals", value=True),)
            ),
        ),
        CustomFormat(
            id="audio-flac",
            name="Codec FLAC",
            description="Le livre audio est encodé en FLAC.",
            content_types=("audiobook",),
            conditions=ConditionGroup(
                conditions=(Condition(field="codec", operator="equals", value="flac"),)
            ),
        ),
        CustomFormat(
            id="audio-high-bitrate",
            name="Débit audio élevé",
            description="Le débit audio est d'au moins 192 kbps.",
            content_types=("audiobook",),
            conditions=ConditionGroup(
                conditions=(Condition(field="bitrate", operator="greater_or_equal", value=192),)
            ),
        ),
    )

    ebook_formats = (
        "language-french",
        "book-title-match",
        "series-match",
        "ebook-epub",
        "ebook-matching-author",
        "requested-volume",
        "multi-volume-bundle",
    )
    audio_formats = (
        "language-french",
        "book-title-match",
        "series-match",
        "ebook-matching-author",
        "requested-volume",
        "multi-volume-bundle",
        "audio-flac",
        "audio-high-bitrate",
    )
    profiles = []
    content_profiles: tuple[tuple[ContentType, tuple[str, ...]], ...] = (
        ("ebook", ebook_formats),
        ("audiobook", audio_formats),
    )
    for content_type, format_ids in content_profiles:
        label = "ebooks" if content_type == "ebook" else "livres audio"
        for profile_id, profile_name, weights in (
            ("equilibre", "Équilibré", (40, 90, 15, 25, 60, 120, -500, 25, 20)),
            ("exigeant", "Exigeant", (80, 120, 25, 40, 80, 250, -800, 60, 40)),
            ("souple", "Souple", (20, 70, 10, 10, 40, 60, -250, 10, 10)),
            ("personnalise", "Personnalisé", (0, 0, 0, 0, 0, 0, 0, 0, 0)),
        ):
            score_by_id = dict(
                zip(
                    (
                        "language-french",
                        "book-title-match",
                        "series-match",
                        "ebook-epub",
                        "ebook-matching-author",
                        "requested-volume",
                        "multi-volume-bundle",
                        "audio-flac",
                        "audio-high-bitrate",
                    ),
                    weights,
                    strict=True,
                )
            )
            profiles.append(
                ScoringProfile(
                    id=f"{content_type}-{profile_id}",
                    name=f"{profile_name} – {label}",
                    content_type=content_type,
                    enabled=(profile_id == "equilibre"),
                    format_scores=tuple(
                        ProfileFormatScore(format_id=format_id, score=score_by_id[format_id])
                        for format_id in format_ids
                    ),
                    minimum_score=0,
                    target_score=0,
                    minimum_improvement=0,
                )
            )

    return ScoringConfiguration(custom_formats=formats, profiles=tuple(profiles))


def load_scoring_configuration() -> ScoringConfiguration:
    """Load and validate the saved configuration, or return safe starter defaults."""
    settings = load_config_file("custom_scores_v2")
    raw = settings.get(CONFIG_KEY)
    if raw is None:
        return default_scoring_configuration()
    if not isinstance(raw, dict):
        raise TypeError(f"{CONFIG_KEY} must contain a JSON object")
    return configuration_from_dict(raw)


def save_scoring_configuration(configuration: ScoringConfiguration) -> bool:
    """Validate and persist the V2 configuration in its dedicated settings file."""
    serialized: dict[str, Any] = configuration_to_dict(configuration)
    return save_config_file("custom_scores_v2", {CONFIG_KEY: serialized})


def save_scoring_configuration_dict(raw: dict[str, Any]) -> bool:
    """Validate a JSON-compatible payload before persisting it."""
    return save_scoring_configuration(configuration_from_dict(raw))
