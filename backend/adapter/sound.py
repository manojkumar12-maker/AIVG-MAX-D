"""Sound-design planning (Phase 5.5): pure validation and normalisation.

The plan is one versioned ``sound_plan`` artifact whose data is
``{"cues": [...]}``. This module only shapes and checks that data against the
project's scenes, shots, canon characters and extracted dialogue lines —
nothing here touches the GPU, a provider, the audio bible
(``project.audio.cues``, Phase 5.2, left untouched) or writes to disk.
Malformed patches return ``None``; reference and rule checks return a report
with explicit error codes so the API can answer 422 with the problems.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from .continuity import FIELD_LIMIT, _sid

CUE_TYPES = ("ambience", "foley", "sfx", "music")
CUE_STATUSES = ("planned", "approved")
MAX_CUES = 200
DESCRIPTION_LIMIT = 2000
MAX_DURATION_SECONDS = 3600.0
MIN_INTENSITY = 0
MAX_INTENSITY = 10
DEFAULT_INTENSITY = 5

CUE_TEXT_FIELDS = ("name", "description", "start", "notes")
CUE_REF_FIELDS = ("scene_id", "shot_id", "character_id", "dialogue_line_id")

_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


# ---- empty shapes -----------------------------------------------------------

def empty_cue() -> dict[str, Any]:
    """Default sound cue shape (no automation, provider or audio asset)."""
    return {
        "id": "",
        "type": "",
        "name": "",
        "description": "",
        "scene_id": "",
        "shot_id": "",
        "character_id": "",
        "dialogue_line_id": "",
        "start": "",
        "duration_seconds": None,
        "intensity": DEFAULT_INTENSITY,
        "notes": "",
        "status": "planned",
    }


def empty_plan() -> dict[str, Any]:
    return {"cues": []}


# ---- shape validation (write path) ------------------------------------------

def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def normalize_cue(patch: Any, *, partial: bool = False) -> dict[str, Any] | None:
    """Validate a cue create (full) or update (partial) patch.

    ``partial=True`` only normalises the fields present in the patch, so an
    update can never blank out fields the caller did not send. Reference
    existence is checked separately by :func:`validate_plan`; this function
    only checks types, enums and bounds.
    """
    if not isinstance(patch, dict):
        return None
    data: dict[str, Any] = {}

    if "id" in patch and not partial:
        cue_id = _sid(patch.get("id"))
        if cue_id and not _ID_PATTERN.match(cue_id):
            return None
        data["id"] = cue_id

    if "type" in patch or not partial:
        cue_type = _sid(patch.get("type"))
        if cue_type not in CUE_TYPES:
            return None
        data["type"] = cue_type

    if "name" in patch or not partial:
        name = _sid(patch.get("name"))
        if not name:
            return None
        data["name"] = name

    if "status" in patch or not partial:
        status = _sid(patch.get("status")) or "planned"
        if status not in CUE_STATUSES:
            return None
        data["status"] = status

    for field in CUE_TEXT_FIELDS:
        if field == "name":
            continue
        if field in patch or not partial:
            raw = patch.get(field)
            if raw is not None and not isinstance(raw, str):
                return None
            text = (raw or "").strip()
            data[field] = text[:DESCRIPTION_LIMIT if field == "description" else FIELD_LIMIT]

    for field in CUE_REF_FIELDS:
        if field in patch or not partial:
            data[field] = _sid(patch.get(field))

    if "duration_seconds" in patch or not partial:
        raw = patch.get("duration_seconds")
        if raw in (None, ""):
            data["duration_seconds"] = None
        else:
            value = _number(raw)
            if value is None or not 0 < value <= MAX_DURATION_SECONDS:
                return None
            data["duration_seconds"] = round(value, 3)

    if "intensity" in patch or not partial:
        raw = patch.get("intensity", DEFAULT_INTENSITY)
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            return None
        if not MIN_INTENSITY <= raw <= MAX_INTENSITY:
            return None
        data["intensity"] = int(raw)

    return data


def normalize_plan(payload: Any) -> dict[str, Any] | None:
    """Validate a whole plan payload (``{"cues": [...]}``); ``None`` when the
    envelope or any cue shape is malformed."""
    if not isinstance(payload, dict):
        return None
    cues = payload.get("cues")
    if not isinstance(cues, list) or len(cues) > MAX_CUES:
        return None
    out = []
    for raw in cues:
        cue = normalize_cue(raw)
        if cue is None:
            return None
        out.append(cue)
    return {"cues": out}


# ---- reference + rule validation --------------------------------------------

def ref_context(project: dict[str, Any], dialogue_lines: list | None = None) -> dict[str, Any]:
    """Collect the ids a cue may reference from a project read.

    Pure: scenes map to their shot ids, plus canon character ids and the
    extracted dialogue line ids (when a dialogue artifact exists).
    """
    scenes: dict[str, set[str]] = {}
    for scene in project.get("scenes", []) or []:
        if isinstance(scene, dict) and scene.get("id"):
            scenes[scene["id"]] = {s.get("id") for s in scene.get("shots", []) if isinstance(s, dict)}
    continuity_data = project.get("continuity")
    characters = continuity_data.get("characters", []) if isinstance(continuity_data, dict) else []
    return {
        "scenes": scenes,
        "characters": {c.get("id") for c in characters if isinstance(c, dict) and c.get("id")},
        "dialogue_lines": {line.get("id") for line in (dialogue_lines or []) if isinstance(line, dict)},
    }


def _error(code: str, message: str, cue_index: int | None = None,
           cue_id: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"code": code, "message": message}
    if cue_index is not None:
        out["cue_index"] = cue_index
    if cue_id:
        out["cue_id"] = cue_id
    return out


def validate_plan(cues: Any, context: dict[str, Any]) -> dict[str, Any]:
    """Check a list of cues against the project reference context.

    Returns ``{"ok", "errors", "warnings", "cue_count"}``. Errors block save
    and approval; warnings never do (for example a cue not anchored to a
    scene, which is legal for film-wide ambience).
    """
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    if not isinstance(cues, list):
        return {"ok": False, "cue_count": 0,
                "errors": [_error("invalid_plan", "Plan cues must be a list.")],
                "warnings": warnings}
    if len(cues) > MAX_CUES:
        errors.append(_error("too_many_cues", f"A plan holds at most {MAX_CUES} cues."))

    scenes = context.get("scenes", {})
    characters = context.get("characters", set())
    dialogue_lines = context.get("dialogue_lines", set())
    seen_ids: set[str] = set()

    for index, cue in enumerate(cues):
        if not isinstance(cue, dict):
            errors.append(_error("invalid_cue", "Cue must be an object.", index))
            continue
        cue_id = _sid(cue.get("id"))
        cue_type = _sid(cue.get("type"))
        if cue_type not in CUE_TYPES:
            errors.append(_error("invalid_cue_type",
                                 f"Unknown cue type {cue_type!r}; expected one of {', '.join(CUE_TYPES)}.",
                                 index, cue_id))
        if not _sid(cue.get("name")):
            errors.append(_error("missing_name", "Cue needs a name.", index, cue_id))
        status = _sid(cue.get("status")) or "planned"
        if status not in CUE_STATUSES:
            errors.append(_error("invalid_status", f"Unknown cue status {status!r}.", index, cue_id))
        if cue_id:
            if cue_id in seen_ids:
                errors.append(_error("duplicate_cue_id", f"Duplicate cue id {cue_id!r}.", index, cue_id))
            seen_ids.add(cue_id)

        duration = cue.get("duration_seconds")
        if duration is not None:
            value = _number(duration)
            if value is None or not 0 < value <= MAX_DURATION_SECONDS:
                errors.append(_error("invalid_duration",
                                     f"Duration must be between 0 and {int(MAX_DURATION_SECONDS)} seconds.",
                                     index, cue_id))
        intensity = cue.get("intensity", DEFAULT_INTENSITY)
        if isinstance(intensity, bool) or not isinstance(intensity, (int, float)) \
                or not MIN_INTENSITY <= intensity <= MAX_INTENSITY:
            errors.append(_error("invalid_intensity",
                                 f"Intensity must be between {MIN_INTENSITY} and {MAX_INTENSITY}.",
                                 index, cue_id))

        scene_id = _sid(cue.get("scene_id"))
        shot_id = _sid(cue.get("shot_id"))
        character_id = _sid(cue.get("character_id"))
        line_id = _sid(cue.get("dialogue_line_id"))
        if scene_id and scene_id not in scenes:
            errors.append(_error("unknown_scene", f"Unknown scene {scene_id!r}.", index, cue_id))
        if shot_id:
            if not scene_id:
                errors.append(_error("shot_without_scene",
                                     "A shot reference needs its scene id.", index, cue_id))
            elif scene_id in scenes and shot_id not in scenes[scene_id]:
                errors.append(_error("shot_scene_mismatch",
                                     f"Shot {shot_id!r} does not belong to scene {scene_id!r}.",
                                     index, cue_id))
        if character_id and character_id not in characters:
            errors.append(_error("unknown_character", f"Unknown character {character_id!r}.", index, cue_id))
        if line_id and line_id not in dialogue_lines:
            errors.append(_error("unknown_dialogue_line",
                                 f"Unknown dialogue line {line_id!r}.", index, cue_id))
        if not scene_id:
            warnings.append(_error("no_scene", "Cue is not anchored to a scene (film-wide).", index, cue_id))

    return {"ok": not errors, "cue_count": len(cues), "errors": errors, "warnings": warnings}


def plan_digest(cues: list[dict[str, Any]]) -> str:
    """Stable content digest used to detect an identical re-save (idempotency)."""
    payload = json.dumps(cues, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode()).hexdigest()
