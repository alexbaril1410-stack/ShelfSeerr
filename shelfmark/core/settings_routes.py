"""Settings: ``/api/settings`` and its per-tab read, update and action routes."""

from __future__ import annotations

import sqlite3
from importlib import import_module
from typing import TYPE_CHECKING

from flask import jsonify, request

from shelfmark.core.logger import setup_logger

if TYPE_CHECKING:
    from collections.abc import Callable

    from flask import Flask
    from werkzeug.wrappers import Response

logger = setup_logger(__name__)

_SETTINGS_ERRORS = (ImportError, OSError, RuntimeError, TypeError, ValueError, sqlite3.Error)


def register_settings_routes(
    app: Flask,
    login_required: Callable[..., Callable[..., Response | tuple[Response, int]]],
) -> None:
    """Register the settings routes.

    ``login_required`` is the app's decorator. It is also what limits these paths to an
    admin session when authentication is on, so it has to be the same one the other routes use.
    """

    @app.route("/api/settings/custom-scores-v2", methods=["GET"])
    @login_required
    def api_custom_scores_v2_get() -> Response | tuple[Response, int]:
        """Return the versioned custom scoring configuration."""
        try:
            from shelfmark.release_sources.prowlarr.scoring_config_store import (
                load_scoring_configuration,
            )
            from shelfmark.release_sources.prowlarr.scoring_models import (
                configuration_to_dict,
            )

            return jsonify(configuration_to_dict(load_scoring_configuration()))
        except _SETTINGS_ERRORS as e:
            logger.error_trace(f"Scoring configuration read error: {e}")
            return jsonify({"error": str(e)}), 500

    @app.route("/api/settings/custom-scores-v2", methods=["PUT"])
    @login_required
    def api_custom_scores_v2_update() -> Response | tuple[Response, int]:
        """Validate and save the versioned scoring configuration."""
        try:
            from shelfmark.release_sources.prowlarr.scoring_config_store import (
                save_scoring_configuration_dict,
            )

            payload = request.get_json(silent=True)
            if not isinstance(payload, dict):
                return jsonify({"error": "Le corps de la requête doit être un objet JSON."}), 400
            saved = save_scoring_configuration_dict(payload)
            if not saved:
                return jsonify({"error": "Impossible d'enregistrer la configuration."}), 500
            return jsonify({"success": True, "message": "Configuration enregistrée."})
        except (ValueError, TypeError) as e:
            return jsonify({"error": str(e)}), 400
        except _SETTINGS_ERRORS as e:
            logger.error_trace(f"Scoring configuration save error: {e}")
            return jsonify({"error": str(e)}), 500

    @app.route("/api/settings/custom-scores-v2/simulate", methods=["POST"])
    @login_required
    def api_custom_scores_v2_simulate() -> Response | tuple[Response, int]:
        """Run a read-only comparison against the unsaved or saved configuration."""
        try:
            from shelfmark.release_sources.prowlarr.scoring_models import (
                configuration_from_dict,
            )
            from shelfmark.release_sources.prowlarr.scoring_simulator import (
                simulate_release,
                simulation_to_dict,
            )

            payload = request.get_json(silent=True)
            if not isinstance(payload, dict):
                return jsonify({"error": "Le corps de la requête doit être un objet JSON."}), 400
            raw_configuration = payload.get("configuration")
            if not isinstance(raw_configuration, dict):
                return jsonify({"error": "Configuration de notation manquante."}), 400
            content_type = payload.get("content_type")
            if content_type not in ("ebook", "audiobook"):
                return jsonify({"error": "Type de contenu invalide."}), 400
            metadata = payload.get("metadata", {})
            context = payload.get("context", {})
            current_scores = payload.get("current_scores", {})
            profile_ids = payload.get("profile_ids")
            if not isinstance(metadata, dict) or not isinstance(context, dict):
                return jsonify(
                    {"error": "Les métadonnées et le contexte doivent être des objets JSON."}
                ), 400
            if not isinstance(current_scores, dict):
                return jsonify({"error": "Les scores actuels doivent être un objet JSON."}), 400
            if profile_ids is not None and (
                not isinstance(profile_ids, list)
                or not all(isinstance(item, str) for item in profile_ids)
            ):
                return jsonify({"error": "La sélection des profils est invalide."}), 400

            configuration = configuration_from_dict(raw_configuration)
            result = simulate_release(
                configuration=configuration,
                content_type=content_type,
                metadata=metadata,
                context=context,
                current_scores=current_scores,
                profile_ids=tuple(profile_ids) if profile_ids is not None else None,
            )
            return jsonify(simulation_to_dict(result))
        except (ValueError, TypeError) as e:
            return jsonify({"error": str(e)}), 400
        except _SETTINGS_ERRORS as e:
            logger.error_trace(f"Scoring simulation error: {e}")
            return jsonify({"error": str(e)}), 500

    @app.route("/api/settings/custom-scores-v2/compare", methods=["POST"])
    @login_required
    def api_custom_scores_v2_compare() -> Response | tuple[Response, int]:
        """Compare legacy and v2 scoring for one release without changing live results."""
        try:
            from types import SimpleNamespace

            from shelfmark.release_sources import Release
            from shelfmark.release_sources.prowlarr.scoring_comparison import (
                compare_release_scoring,
            )
            from shelfmark.release_sources.prowlarr.scoring_models import (
                configuration_from_dict,
            )

            payload = request.get_json(silent=True)
            if not isinstance(payload, dict):
                return jsonify({"error": "Le corps de la requête doit être un objet JSON."}), 400
            raw_configuration = payload.get("configuration")
            raw_release = payload.get("release")
            raw_book = payload.get("book", {})
            content_type = payload.get("content_type")
            if not isinstance(raw_configuration, dict):
                return jsonify({"error": "Configuration de notation manquante."}), 400
            if not isinstance(raw_release, dict) or not all(
                isinstance(raw_release.get(key), str) and raw_release[key]
                for key in ("source", "source_id", "title")
            ):
                return jsonify({"error": "Informations de publication invalides."}), 400
            if not isinstance(raw_book, dict):
                return jsonify(
                    {"error": "Les informations du livre doivent être un objet JSON."}
                ), 400
            if content_type not in ("ebook", "audiobook"):
                return jsonify({"error": "Type de contenu invalide."}), 400
            if not isinstance(raw_release.get("extra", {}), dict):
                return jsonify(
                    {"error": "Les métadonnées complémentaires doivent être un objet JSON."}
                ), 400
            profile_ids = payload.get("profile_ids")
            if profile_ids is not None and (
                not isinstance(profile_ids, list)
                or not all(isinstance(item, str) for item in profile_ids)
            ):
                return jsonify({"error": "La sélection des profils est invalide."}), 400

            allowed_release_fields = {
                "source",
                "source_id",
                "title",
                "format",
                "language",
                "size",
                "size_bytes",
                "download_url",
                "info_url",
                "indexer",
                "seeders",
                "peers",
                "content_type",
                "extra",
            }
            release = Release(
                **{
                    key: value
                    for key, value in raw_release.items()
                    if key in allowed_release_fields
                }
            )
            book = SimpleNamespace(**raw_book)
            configuration = configuration_from_dict(raw_configuration)
            result = compare_release_scoring(
                configuration,
                release,
                book,
                content_type,
                profile_ids=tuple(profile_ids) if profile_ids is not None else None,
            )
            return jsonify(result)
        except (ValueError, TypeError) as e:
            return jsonify({"error": str(e)}), 400
        except _SETTINGS_ERRORS as e:
            logger.error_trace(f"Scoring comparison error: {e}")
            return jsonify({"error": str(e)}), 500

    @app.route("/api/settings", methods=["GET"])
    @login_required
    def api_settings_get_all() -> Response | tuple[Response, int]:
        """Get all settings tabs with their fields and current values.

        Returns:
            flask.Response: JSON with all settings tabs.

        """
        try:
            import_module("shelfmark.config.notifications_settings")
            import_module("shelfmark.config.security")

            # Ensure settings are registered by importing settings modules
            # This triggers the @register_settings decorators
            import_module("shelfmark.config.settings")
            import_module("shelfmark.config.users_settings")
            from shelfmark.core.settings_registry import serialize_all_settings

            data = serialize_all_settings(include_values=True)
            return jsonify(data)
        except _SETTINGS_ERRORS as e:
            logger.error_trace(f"Settings get error: {e}")
            return jsonify({"error": str(e)}), 500

    @app.route("/api/settings/<tab_name>", methods=["GET"])
    @login_required
    def api_settings_get_tab(tab_name: str) -> Response | tuple[Response, int]:
        """Get settings for a specific tab.

        Path Parameters:
            tab_name (str): Settings tab name (e.g., "general", "hardcover")

        Returns:
            flask.Response: JSON with tab settings and values.

        """
        try:
            import_module("shelfmark.config.notifications_settings")
            import_module("shelfmark.config.security")

            # Ensure settings are registered
            import_module("shelfmark.config.settings")
            import_module("shelfmark.config.users_settings")
            from shelfmark.core.settings_registry import (
                get_settings_tab,
                serialize_tab,
            )

            tab = get_settings_tab(tab_name)
            if not tab:
                return jsonify({"error": f"Unknown settings tab: {tab_name}"}), 404

            return jsonify(serialize_tab(tab, include_values=True))
        except _SETTINGS_ERRORS as e:
            logger.error_trace(f"Settings get tab error: {e}")
            return jsonify({"error": str(e)}), 500

    @app.route("/api/settings/<tab_name>", methods=["PUT"])
    @login_required
    def api_settings_update_tab(tab_name: str) -> Response | tuple[Response, int]:
        """Update settings for a specific tab.

        Path Parameters:
            tab_name (str): Settings tab name

        Request Body:
            JSON object with setting keys and values to update.

        Returns:
            flask.Response: JSON with update result.

        """
        try:
            import_module("shelfmark.config.notifications_settings")
            import_module("shelfmark.config.security")

            # Ensure settings are registered
            import_module("shelfmark.config.settings")
            import_module("shelfmark.config.users_settings")
            from shelfmark.core.settings_registry import (
                get_settings_tab,
                update_settings,
            )

            tab = get_settings_tab(tab_name)
            if not tab:
                return jsonify({"error": f"Unknown settings tab: {tab_name}"}), 404

            values = request.get_json(silent=True)
            if values is None or not isinstance(values, dict):
                return jsonify({"error": "Request body must be a JSON object"}), 400

            # If no values to update, return success with empty updated list
            if not values:
                return jsonify({"success": True, "message": "No changes to save", "updated": []})

            result = update_settings(tab_name, values)

            if result["success"]:
                return jsonify(result)
            return jsonify(result), 400
        except _SETTINGS_ERRORS as e:
            logger.error_trace(f"Settings update error: {e}")
            return jsonify({"error": str(e)}), 500

    @app.route("/api/settings/<tab_name>/action/<action_key>", methods=["POST"])
    @login_required
    def api_settings_execute_action(
        tab_name: str, action_key: str
    ) -> Response | tuple[Response, int]:
        """Execute a settings action (e.g., test connection).

        Path Parameters:
            tab_name (str): Settings tab name
            action_key (str): Action key to execute

        Request Body (optional):
            JSON object with current form values (unsaved)

        Returns:
            flask.Response: JSON with action result.

        """
        try:
            import_module("shelfmark.config.notifications_settings")
            import_module("shelfmark.config.security")

            # Ensure settings are registered
            import_module("shelfmark.config.settings")
            import_module("shelfmark.config.users_settings")
            from shelfmark.core.settings_registry import execute_action

            # Get current form values if provided (for testing with unsaved values)
            current_values = request.get_json(silent=True) or {}

            result = execute_action(tab_name, action_key, current_values)

            if result["success"]:
                return jsonify(result)
            return jsonify(result), 400
        except _SETTINGS_ERRORS as e:
            logger.error_trace(f"Settings action error: {e}")
            return jsonify({"error": str(e)}), 500
