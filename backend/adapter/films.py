"""Film Project data model and store.

Flat-JSON persistence under STATE_DIR/films/<project_id>/project.json, mirroring
the jobs.json sidecar pattern: no database while the studio is single-user on
one Colab VM. A project holds its Film Bible (logline, style guide, characters,
world), an ordered scene list and, per scene, shots with prompt/model/approval
state that later phases map onto the existing generation pipeline.
"""
from __future__ import annotations

import json
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from . import config
from . import continuity
from . import audio
from . import dialogue
from . import sound

SHOT_STATUSES = ("draft", "awaiting_approval", "approved", "rejected")
ARTIFACT_KINDS = ("concept", "treatment", "screenplay", "scene_breakdown",
                  "storyboard", "dialogue", "sound_plan")
ARTIFACT_STATUSES = ("draft", "approved")


def _now() -> float:
    return time.time()


class FilmStore:
    def __init__(self, root: Path | None = None):
        self.root = root or (config.STATE_DIR / "films")
        self.lock = threading.Lock()

    # ---- paths -----------------------------------------------------------
    def _dir(self, project_id: str) -> Path:
        return self.root / project_id

    def _path(self, project_id: str) -> Path:
        return self._dir(project_id) / "project.json"

    # ---- persistence -----------------------------------------------------
    def _read(self, project_id: str) -> dict[str, Any] | None:
        path = self._path(project_id)
        try:
            return json.loads(path.read_text())
        except (OSError, ValueError):
            return None

    def _write(self, project: dict[str, Any]) -> None:
        path = self._path(project["id"])
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(project, indent=1))
        os.replace(tmp, path)

    # ---- projects --------------------------------------------------------
    def list(self) -> list[dict[str, Any]]:
        with self.lock:
            projects = []
            if self.root.exists():
                for d in sorted(self.root.iterdir()):
                    if d.is_dir():
                        p = self._read(d.name)
                        if p:
                            projects.append(self._summary(p))
            return projects

    @staticmethod
    def _summary(p: dict[str, Any]) -> dict[str, Any]:
        shots = [s for sc in p.get("scenes", []) for s in sc.get("shots", [])]
        return {
            "id": p["id"],
            "title": p["title"],
            "logline": p.get("bible", {}).get("logline"),
            "scene_count": len(p.get("scenes", [])),
            "shot_count": len(shots),
            "approved_shots": sum(1 for s in shots if s.get("status") == "approved"),
            "created_at": p.get("created_at"),
            "updated_at": p.get("updated_at"),
        }

    def create(self, title: str, bible: dict[str, Any] | None = None) -> dict[str, Any]:
        now = _now()
        with self.lock:
            project_id = f"{now:.0f}-{uuid.uuid4().hex[:8]}"
            project = {
                "id": project_id,
                "title": title.strip() or "Untitled",
                "bible": bible or {"logline": "", "style_guide": "", "characters": [], "world": ""},
                "scenes": [],
                "created_at": now,
                "updated_at": now,
            }
            self._write(project)
            return project

    def get(self, project_id: str) -> dict[str, Any] | None:
        with self.lock:
            return self._read(project_id)

    def update(self, project_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        with self.lock:
            project = self._read(project_id)
            if project is None:
                return None
            if "title" in patch:
                project["title"] = str(patch["title"]).strip() or project["title"]
            if "bible" in patch and isinstance(patch["bible"], dict):
                project["bible"].update(patch["bible"])
            project["updated_at"] = _now()
            self._write(project)
            return project

    def delete(self, project_id: str) -> bool:
        with self.lock:
            d = self._dir(project_id)
            if not d.exists():
                return False
            import shutil
            shutil.rmtree(d)
            return True

    # ---- scenes ----------------------------------------------------------
    def add_scene(self, project_id: str, title: str, bible_refs: str = "") -> dict[str, Any] | None:
        with self.lock:
            project = self._read(project_id)
            if project is None:
                return None
            scene = {
                "id": uuid.uuid4().hex[:8],
                "order": len(project["scenes"]),
                "title": title.strip() or f"Scene {len(project['scenes']) + 1}",
                "bible_refs": bible_refs,
                "shots": [],
            }
            project["scenes"].append(scene)
            project["updated_at"] = _now()
            self._write(project)
            return scene

    def delete_scene(self, project_id: str, scene_id: str) -> bool:
        with self.lock:
            project = self._read(project_id)
            if project is None:
                return False
            before = len(project["scenes"])
            project["scenes"] = [s for s in project["scenes"] if s["id"] != scene_id]
            if len(project["scenes"]) == before:
                return False
            for i, s in enumerate(project["scenes"]):
                s["order"] = i
            project["updated_at"] = _now()
            self._write(project)
            return True

    # ---- shots -----------------------------------------------------------
    def add_shot(self, project_id: str, scene_id: str, prompt: str,
                 model: str = "sd15", params: dict[str, Any] | None = None) -> dict[str, Any] | None:
        with self.lock:
            project = self._read(project_id)
            scene = self._find_scene(project, scene_id) if project else None
            if scene is None:
                return None
            shot = {
                "id": uuid.uuid4().hex[:8],
                "prompt": prompt,
                "model": model,
                "params": params or {},
                "status": "draft",
                "artifact_ids": [],
                "approved_by": None,
                "created_at": _now(),
            }
            scene["shots"].append(shot)
            project["updated_at"] = _now()
            self._write(project)
            return shot

    def set_shot_status(self, project_id: str, scene_id: str, shot_id: str,
                        status: str, approved_by: str | None = None) -> dict[str, Any] | None:
        if status not in SHOT_STATUSES:
            return None
        with self.lock:
            project = self._read(project_id)
            scene = self._find_scene(project, scene_id) if project else None
            shot = next((s for s in scene["shots"] if s["id"] == shot_id), None) if scene else None
            if shot is None:
                return None
            shot["status"] = status
            shot["approved_by"] = approved_by if status == "approved" else None
            project["updated_at"] = _now()
            self._write(project)
            return shot

    # ---- shot image generations (Phase 3A) --------------------------------
    @staticmethod
    def _find_shot(project: dict[str, Any], scene_id: str, shot_id: str) -> dict[str, Any] | None:
        scene = next((s for s in project.get("scenes", []) if s.get("id") == scene_id), None)
        if scene is None:
            return None
        return next((s for s in scene.get("shots", []) if s.get("id") == shot_id), None)

    def add_shot_generation(self, project_id: str, scene_id: str, shot_id: str,
                            job_id: str, workflow_id: str, prompt: str,
                            negative_prompt: str = "", model: str = "",
                            params: dict[str, Any] | None = None) -> dict[str, Any] | None:
        """Record a submitted generation job on the shot (status: submitted)."""
        with self.lock:
            project = self._read(project_id)
            if project is None:
                return None
            shot = self._find_shot(project, scene_id, shot_id)
            if shot is None:
                return None
            shot.setdefault("generations", []).append({
                "job_id": job_id,
                "workflow_id": workflow_id,
                "model": model,
                "prompt": prompt,
                "negative_prompt": negative_prompt,
                "params": params or {},
                "status": "submitted",
                "output": None,
                "created_at": _now(),
            })
            project["updated_at"] = _now()
            self._write(project)
            return shot["generations"][-1]

    def attach_shot_output(self, project_id: str, scene_id: str, shot_id: str,
                           job_id: str, status: str, output: dict[str, Any] | None = None,
                           error: str | None = None) -> dict[str, Any] | None:
        """Update a submitted generation with its outcome.

        Completed image outputs are appended to shot["images"] and the newest
        one becomes the selected visual. Nothing is ever removed: earlier
        generations stay in the history, and an approved shot's images are
        never modified except by an explicit select call.
        """
        with self.lock:
            project = self._read(project_id)
            if project is None:
                return None
            shot = self._find_shot(project, scene_id, shot_id)
            if shot is None:
                return None
            entry = next((g for g in shot.get("generations", []) if g.get("job_id") == job_id), None)
            if entry is None:
                return None
            if entry.get("status") not in ("submitted",):
                return entry  # already attached; attaching is idempotent
            entry["status"] = status
            if error:
                entry["error"] = error
            if status == "completed" and output:
                entry["output"] = output
                image = {
                    "id": uuid.uuid4().hex[:8],
                    "job_id": job_id,
                    "filename": output.get("filename"),
                    "selected": False,
                    "created_at": _now(),
                }
                shot.setdefault("images", []).append(image)
                if not any(img.get("selected") for img in shot["images"][:-1]):
                    image["selected"] = True
            project["updated_at"] = _now()
            self._write(project)
            return entry

    def select_shot_image(self, project_id: str, scene_id: str, shot_id: str,
                          image_id: str) -> dict[str, Any] | None:
        with self.lock:
            project = self._read(project_id)
            if project is None:
                return None
            shot = self._find_shot(project, scene_id, shot_id)
            if shot is None or not any(img.get("id") == image_id for img in shot.get("images", [])):
                return None
            for img in shot["images"]:
                img["selected"] = img.get("id") == image_id
            project["updated_at"] = _now()
            self._write(project)
            return shot

    # ---- shot video generations (Phase 3B) ---------------------------------
    def add_shot_video_generation(self, project_id: str, scene_id: str, shot_id: str,
                                  job_id: str, workflow_id: str, prompt: str,
                                  source_image_id: str,
                                  negative_prompt: str = "",
                                  params: dict[str, Any] | None = None) -> dict[str, Any] | None:
        """Record a submitted video generation job on the shot (status: submitted).

        The record references the source image by id; nothing is duplicated or
        removed. Previous video generations stay in the history.
        """
        with self.lock:
            project = self._read(project_id)
            if project is None:
                return None
            shot = self._find_shot(project, scene_id, shot_id)
            if shot is None:
                return None
            entry = {
                "job_id": job_id,
                "workflow_id": workflow_id,
                "prompt": prompt,
                "negative_prompt": negative_prompt,
                "source_image_id": source_image_id,
                "params": params or {},
                "status": "submitted",
                "output": None,
                "error": None,
                "created_at": _now(),
            }
            shot.setdefault("video_generations", []).append(entry)
            project["updated_at"] = _now()
            self._write(project)
            return entry

    def attach_shot_video_output(self, project_id: str, scene_id: str, shot_id: str,
                                 job_id: str, status: str,
                                 output: dict[str, Any] | None = None,
                                 error: str | None = None) -> dict[str, Any] | None:
        """Update a submitted video generation with its outcome (idempotent).

        Completed videos are appended to shot["videos"]; the first completed
        video becomes the selected one automatically — after that, only an
        explicit select call changes the selection. A failed generation never
        deletes or replaces earlier videos.
        """
        with self.lock:
            project = self._read(project_id)
            if project is None:
                return None
            shot = self._find_shot(project, scene_id, shot_id)
            if shot is None:
                return None
            entry = next((g for g in shot.get("video_generations", [])
                          if g.get("job_id") == job_id), None)
            if entry is None:
                return None
            if entry.get("status") != "submitted":
                return entry  # already attached; attaching is idempotent
            entry["status"] = status
            if error:
                entry["error"] = error
            if status == "completed" and output:
                entry["output"] = output
                video = {
                    "id": uuid.uuid4().hex[:8],
                    "job_id": job_id,
                    "source_image_id": entry.get("source_image_id"),
                    "filename": output.get("filename"),
                    "selected": False,
                    "created_at": _now(),
                }
                shot.setdefault("videos", []).append(video)
                if not any(v.get("selected") for v in shot["videos"][:-1]):
                    video["selected"] = True
            project["updated_at"] = _now()
            self._write(project)
            return entry

    def select_shot_video(self, project_id: str, scene_id: str, shot_id: str,
                          video_id: str) -> dict[str, Any] | None:
        """Pick which generated video is the shot's preferred output."""
        with self.lock:
            project = self._read(project_id)
            if project is None:
                return None
            shot = self._find_shot(project, scene_id, shot_id)
            if shot is None or not any(v.get("id") == video_id for v in shot.get("videos", [])):
                return None
            for v in shot["videos"]:
                v["selected"] = v.get("id") == video_id
            project["updated_at"] = _now()
            self._write(project)
            return shot

    # ---- continuity (Phase 4) ----------------------------------------------
    @staticmethod
    def _ensure_continuity(project: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(project.get("continuity"), dict):
            project["continuity"] = continuity.empty_continuity()
        return project["continuity"]

    def get_continuity(self, project_id: str) -> dict[str, Any] | None:
        with self.lock:
            project = self._read(project_id)
            if project is None:
                return None
            return self._ensure_continuity(project)

    def update_film_continuity(self, project_id: str,
                               patch: dict[str, Any]) -> dict[str, Any] | None:
        """Replace film-level canon with a validated continuity block.

        Edit-only: never touches scenes, shots, generations or selections.
        Returns ``None`` when the project is unknown or the patch is malformed.
        """
        from . import continuity
        data = continuity.normalize_film_continuity(patch)
        if data is None:
            return None
        with self.lock:
            project = self._read(project_id)
            if project is None:
                return None
            project["continuity"] = data
            project["updated_at"] = _now()
            self._write(project)
            return data

    def update_scene_continuity(self, project_id: str, scene_id: str,
                                patch: dict[str, Any]) -> dict[str, Any] | None:
        from . import continuity
        data = continuity.normalize_override(patch)
        if data is None:
            return None
        with self.lock:
            project = self._read(project_id)
            scene = self._find_scene(project, scene_id) if project else None
            if scene is None:
                return None
            scene["continuity"] = data
            project["updated_at"] = _now()
            self._write(project)
            return data

    def update_shot_continuity(self, project_id: str, scene_id: str, shot_id: str,
                               patch: dict[str, Any]) -> dict[str, Any] | None:
        from . import continuity
        data = continuity.normalize_override(patch)
        if data is None:
            return None
        with self.lock:
            project = self._read(project_id)
            shot = self._find_shot(project, scene_id, shot_id) if project else None
            if shot is None:
                return None
            shot["continuity"] = data
            project["updated_at"] = _now()
            self._write(project)
            return data

    # ---- audio bible, voice identity, cues (Phase 5.2) ---------------------
    @staticmethod
    def _ensure_audio(project: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(project.get("audio"), dict):
            project["audio"] = {"bible": audio.empty_audio_bible(), "cues": []}
        if not isinstance(project["audio"].get("bible"), dict):
            project["audio"]["bible"] = audio.empty_audio_bible()
        if not isinstance(project["audio"].get("cues"), list):
            project["audio"]["cues"] = []
        return project["audio"]

    def get_audio(self, project_id: str) -> dict[str, Any] | None:
        with self.lock:
            project = self._read(project_id)
            if project is None:
                return None
            return self._ensure_audio(project)

    def update_audio_bible(self, project_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        """Edit-only audio bible update: touches only its own five fields."""
        data = audio.normalize_audio_bible(patch)
        if data is None:
            return None
        with self.lock:
            project = self._read(project_id)
            if project is None:
                return None
            store = self._ensure_audio(project)
            store["bible"].update(data)
            project["updated_at"] = _now()
            self._write(project)
            return store["bible"]

    def get_character_voice(self, project_id: str, character_id: str) -> dict[str, Any] | None:
        with self.lock:
            project = self._read(project_id)
            if project is None:
                return None
            character = self._find_character(project, character_id)
            if character is None:
                return None
            voice = character.get("voice")
            return dict(audio.empty_voice(), **voice) if isinstance(voice, dict) else audio.empty_voice()

    def update_character_voice(self, project_id: str, character_id: str,
                               patch: dict[str, Any]) -> dict[str, Any] | None:
        """Edit-only voice identity on an existing canon character.

        Only ``character["voice"]`` is written: appearance, wardrobe and every
        other canon field are left untouched. Unknown characters return None.
        """
        data = audio.normalize_voice(patch)
        if data is None:
            return None
        with self.lock:
            project = self._read(project_id)
            if project is None:
                return None
            character = self._find_character(project, character_id)
            if character is None:
                return None
            merged = dict(audio.empty_voice(), **(character.get("voice") or {}))
            merged.update(data)
            character["voice"] = merged
            project["updated_at"] = _now()
            self._write(project)
            return merged

    def add_cue(self, project_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        """Append one audio cue. References to scenes, shots and characters are
        validated against the project; unknown ids are rejected, never invented."""
        data = audio.normalize_cue(patch)
        if data is None:
            return None
        with self.lock:
            project = self._read(project_id)
            if project is None:
                return None
            if not self._cue_refs_valid(project, data):
                return None
            store = self._ensure_audio(project)
            if len(store["cues"]) >= audio.MAX_CUES:
                return None
            cue = {"id": uuid.uuid4().hex[:8], "created_at": _now(), **data}
            store["cues"].append(cue)
            project["updated_at"] = _now()
            self._write(project)
            return cue

    def update_cue(self, project_id: str, cue_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        """Partial cue update: only the sent fields change, the rest and the
        cue's stable id are preserved."""
        data = audio.normalize_cue(patch, partial=True)
        if data is None:
            return None
        with self.lock:
            project = self._read(project_id)
            if project is None:
                return None
            store = self._ensure_audio(project)
            cue = next((c for c in store["cues"] if c.get("id") == cue_id), None)
            if cue is None:
                return None
            if not self._cue_refs_valid(project, {**cue, **data}):
                return None
            cue.update(data)
            project["updated_at"] = _now()
            self._write(project)
            return cue

    @staticmethod
    def _find_character(project: dict[str, Any], character_id: str) -> dict[str, Any] | None:
        continuity_data = project.get("continuity")
        characters = continuity_data.get("characters", []) if isinstance(continuity_data, dict) else []
        return next((c for c in characters if c.get("id") == character_id), None)

    @staticmethod
    def _cue_refs_valid(project: dict[str, Any], cue: dict[str, Any]) -> bool:
        scene_id = cue.get("scene_id") or ""
        shot_id = cue.get("shot_id") or ""
        character_id = cue.get("character_id") or ""
        scene = None
        if scene_id:
            scene = next((s for s in project.get("scenes", []) if s.get("id") == scene_id), None)
            if scene is None:
                return False
        if shot_id:
            shots = scene.get("shots", []) if scene else \
                [s for sc in project.get("scenes", []) for s in sc.get("shots", [])]
            if not any(s.get("id") == shot_id for s in shots):
                return False
        if character_id and FilmStore._find_character(project, character_id) is None:
            return False
        return True

    # ---- dialogue pipeline (Phase 5.3) --------------------------------------
    @staticmethod
    def _scene_id_for_number(project: dict[str, Any], scene_number: int) -> str:
        """Map a screenplay scene number to a project scene via its applied
        breakdown; scenes created manually have no link and stay unresolved."""
        for scene in project.get("scenes", []):
            if (scene.get("breakdown") or {}).get("number") == scene_number:
                return scene.get("id") or ""
        return ""

    def replace_dialogue(self, project_id: str, source_screenplay_version: int,
                         verified_lines: list[dict[str, Any]]) -> dict | None:
        """Store verified lines as the draft dialogue artifact version.

        Idempotent: line ids are deterministic, and re-extracting the same
        screenplay version over an unapproved draft with the same line-id set
        is a no-op — no duplicate records or versions. An approved dialogue
        artifact is never touched (must be unapproved first), matching the
        add_version convention.
        """
        with self.lock:
            project = self._read(project_id)
            if project is None:
                return None
            characters = (project.get("continuity") or {}).get("characters", [])
            lines = []
            for order, line in enumerate(verified_lines):
                lines.append({
                    "id": dialogue.stable_line_id(source_screenplay_version,
                                                  line["scene_number"], order,
                                                  line["text"]),
                    "scene_number": line["scene_number"],
                    "scene_id": self._scene_id_for_number(project, line["scene_number"]),
                    "character_id": line.get("character_id") or "",
                    "speaker_name": line["speaker_name"],
                    "speaker_resolved": bool(line.get("speaker_resolved")),
                    "text": line["text"],
                    "line_type": line["line_type"],
                    "delivery_note": line.get("delivery_note") or "",
                    "emotion": line.get("emotion") or "",
                    "notes": "",
                })
            data = {"source_screenplay_version": source_screenplay_version,
                    "lines": lines}
            current = self._artifact_entry(project, "dialogue")
            if current and current.get("status") == "approved":
                return None
            if current and current.get("data", {}).get("source_screenplay_version") == source_screenplay_version \
                    and {ln["id"] for ln in current["data"].get("lines", [])} == {ln["id"] for ln in lines}:
                return current  # idempotent re-run: nothing changed
        # add_version takes the lock itself: call it outside our critical section
        return self.add_version(project_id, "dialogue", data)

    def get_dialogue(self, project_id: str) -> dict | None:
        """Active dialogue artifact plus its current validation report."""
        with self.lock:
            project = self._read(project_id)
            if project is None:
                return None
            entry = self._artifact_entry(project, "dialogue")
        if entry is None:
            return {"lines": [], "version": None, "status": None,
                    "problems": ["no dialogue extracted yet"], "reports": []}
        lines = entry.get("data", {}).get("lines", [])
        return {**entry,
                "lines": lines,
                "source_screenplay_version": entry.get("data", {}).get("source_screenplay_version"),
                "problems": dialogue.validate_for_approval(lines),
                "reports": []}

    def update_dialogue_line(self, project_id: str, line_id: str,
                             patch: dict[str, Any]) -> dict | None:
        """Edit one line's text/metadata in place on the active draft.

        Editing an approved artifact is refused (unapprove first), matching the
        existing approved-artifact convention. The line's id and resolved
        references are preserved; a changed text is allowed but the line keeps
        its source linkage.
        """
        data = dialogue.normalize_line_patch(patch)
        if data is None:
            return None
        with self.lock:
            project = self._read(project_id)
            if project is None:
                return None
            entry = self._artifact_entry(project, "dialogue")
            if entry is None or entry.get("status") == "approved":
                return None
            lines = entry["data"].get("lines", [])
            line = next((ln for ln in lines if ln.get("id") == line_id), None)
            if line is None:
                return None
            line.update(data)
            project["updated_at"] = _now()
            self._write(project)
            return line

    # ---- dialogue takes (Phase 5.4, local TTS) ------------------------------
    def submit_dialogue_generation(self, project_id: str, line_id: str,
                                   job_id: str, params: dict[str, Any]) -> dict[str, Any] | None:
        """Record a submitted TTS generation for one dialogue line (draft only).

        Approved dialogue artifacts are locked: no new takes on approved lines.
        The record is append-only; nothing is selected automatically.
        """
        with self.lock:
            project = self._read(project_id)
            if project is None:
                return None
            entry = self._artifact_entry(project, "dialogue")
            if entry is None or entry.get("status") == "approved":
                return None
            line = next((ln for ln in entry["data"].get("lines", [])
                         if ln.get("id") == line_id), None)
            if line is None:
                return None
            gen = {"job_id": job_id, "status": "submitted",
                   "params": params, "output": None, "error": None,
                   "created_at": _now()}
            line.setdefault("generations", []).append(gen)
            project["updated_at"] = _now()
            self._write(project)
            return gen

    def attach_dialogue_output(self, project_id: str, line_id: str, job_id: str,
                               status: str, output: dict[str, Any] | None = None,
                               error: str | None = None) -> dict[str, Any] | None:
        """Update a submitted TTS generation with its outcome.

        Append-only: a completed take is added to the line's takes and never
        auto-selected; failed jobs record the error and never produce a take.
        Attaching twice is idempotent. Works on approved artifacts too (the
        outcome of an already-submitted job is recorded, but no new work).
        """
        with self.lock:
            project = self._read(project_id)
            if project is None:
                return None
            entry = self._artifact_entry(project, "dialogue")
            if entry is None:
                return None
            line = next((ln for ln in entry["data"].get("lines", [])
                         if ln.get("id") == line_id), None)
            if line is None:
                return None
            gen = next((g for g in line.get("generations", [])
                        if g.get("job_id") == job_id), None)
            if gen is None:
                return None
            if gen.get("status") != "submitted":
                return gen  # idempotent
            gen["status"] = status
            if error:
                gen["error"] = error
            if status == "completed" and output:
                take = {"id": uuid.uuid4().hex[:8], "job_id": job_id,
                        "filename": output.get("filename"),
                        "selected": False, "created_at": _now()}
                line.setdefault("takes", []).append(take)
            project["updated_at"] = _now()
            self._write(project)
            return gen

    def select_dialogue_take(self, project_id: str, line_id: str,
                             take_id: str) -> dict[str, Any] | None:
        """Explicit take selection. Never changes anything else; regeneration
        never silently moves the selection."""
        with self.lock:
            project = self._read(project_id)
            if project is None:
                return None
            entry = self._artifact_entry(project, "dialogue")
            if entry is None:
                return None
            line = next((ln for ln in entry["data"].get("lines", [])
                         if ln.get("id") == line_id), None)
            if line is None:
                return None
            take = next((t for t in line.get("takes", []) if t.get("id") == take_id), None)
            if take is None:
                return None
            for t in line.get("takes", []):
                t["selected"] = t.get("id") == take_id
            project["updated_at"] = _now()
            self._write(project)
            return take

    def get_dialogue_line_takes(self, project_id: str, line_id: str) -> dict | None:
        with self.lock:
            project = self._read(project_id)
            if project is None:
                return None
            entry = self._artifact_entry(project, "dialogue")
            if entry is None:
                return None
            line = next((ln for ln in entry["data"].get("lines", [])
                         if ln.get("id") == line_id), None)
            if line is None:
                return None
            return {"generations": line.get("generations", []),
                    "takes": line.get("takes", [])}

    # ---- artifacts (versioned creative stages) ----------------------------
    def _ensure_artifacts(self, project: dict[str, Any]) -> None:
        project.setdefault("artifacts", {})

    def add_version(self, project_id: str, kind: str, data: Any, *,
                    source: str = "agent", usage: dict | None = None) -> dict[str, Any] | None:
        """Append a new version of an artifact kind and make it active.

        An approved artifact is stable: the caller must unapprove it first,
        so regeneration can never silently replace approved creative work.
        """
        if kind not in ARTIFACT_KINDS:
            return None
        with self.lock:
            project = self._read(project_id)
            if project is None:
                return None
            self._ensure_artifacts(project)
            bucket = project["artifacts"].setdefault(kind, {"versions": [], "active": None, "approved_version": None})
            current = self._artifact_by_version(bucket, bucket.get("active"))
            if current and current.get("status") == "approved":
                return None
            version = (max((v["version"] for v in bucket["versions"]), default=0)) + 1
            entry = {
                "version": version,
                "data": data,
                "source": source,
                "status": "draft",
                "created_at": _now(),
            }
            if usage:
                entry["usage"] = usage
            bucket["versions"].append(entry)
            bucket["active"] = version
            project["updated_at"] = _now()
            self._write(project)
            return entry

    @staticmethod
    def _artifact_by_version(bucket: dict, version: Any) -> dict | None:
        return next((v for v in bucket.get("versions", []) if v["version"] == version), None)

    def get_artifact(self, project_id: str, kind: str, version: int | None = None) -> dict | None:
        if kind not in ARTIFACT_KINDS:
            return None
        with self.lock:
            project = self._read(project_id)
            if project is None:
                return None
            bucket = project.get("artifacts", {}).get(kind)
            if not bucket:
                return None
            entry = self._artifact_by_version(bucket, version if version is not None else bucket.get("active"))
            if entry is None:
                return None
            return {
                "kind": kind,
                "project_id": project_id,
                **entry,
                "versions": [{"version": v["version"], "source": v["source"],
                              "status": v["status"], "created_at": v["created_at"]}
                             for v in bucket["versions"]],
                "active_version": bucket.get("active"),
                "approved_version": bucket.get("approved_version"),
            }

    def _artifact_entry(self, project: dict[str, Any], kind: str) -> dict | None:
        """Active artifact entry for a project already read under the lock
        (lock-free variant of get_artifact for internal composition)."""
        bucket = project.get("artifacts", {}).get(kind)
        if not bucket:
            return None
        return self._artifact_by_version(bucket, bucket.get("active"))

    def edit_artifact(self, project_id: str, kind: str, data: Any) -> dict | None:
        """Manual edit of the active artifact: saves a new version, keeps history."""
        if kind not in ARTIFACT_KINDS:
            return None
        with self.lock:
            project = self._read(project_id)
            if project is None:
                return None
            self._ensure_artifacts(project)
            bucket = project["artifacts"].setdefault(kind, {"versions": [], "active": None, "approved_version": None})
            active = self._artifact_by_version(bucket, bucket.get("active"))
            if active is None or active.get("status") == "approved":
                return None
            version = (max((v["version"] for v in bucket["versions"]), default=0)) + 1
            entry = {"version": version, "data": data, "source": "user_edit",
                     "status": "draft", "created_at": _now()}
            bucket["versions"].append(entry)
            bucket["active"] = version
            project["updated_at"] = _now()
            self._write(project)
            return entry

    def set_artifact_status(self, project_id: str, kind: str,
                            status: str | None = None, version: int | None = None) -> dict | None:
        """Approve (status='approved') or unapprove (status=None) the active artifact."""
        if kind not in ARTIFACT_KINDS:
            return None
        with self.lock:
            project = self._read(project_id)
            if project is None:
                return None
            bucket = project.get("artifacts", {}).get(kind)
            if not bucket:
                return None
            entry = self._artifact_by_version(bucket, version if version is not None else bucket.get("active"))
            if entry is None:
                return None
            if status == "approved":
                entry["status"] = "approved"
                bucket["approved_version"] = entry["version"]
            elif status is None:
                entry["status"] = "draft"
                if bucket.get("approved_version") == entry["version"]:
                    bucket["approved_version"] = None
            else:
                return None
            project["updated_at"] = _now()
            self._write(project)
            return entry

    def activate_version(self, project_id: str, kind: str, version: int) -> dict | None:
        with self.lock:
            project = self._read(project_id)
            if project is None:
                return None
            bucket = project.get("artifacts", {}).get(kind)
            entry = self._artifact_by_version(bucket, version) if bucket else None
            if entry is None:
                return None
            bucket["active"] = version
            project["updated_at"] = _now()
            self._write(project)
            return entry

    def list_artifacts(self, project_id: str) -> list[dict] | None:
        with self.lock:
            project = self._read(project_id)
            if project is None:
                return None
            out = []
            for kind in ARTIFACT_KINDS:
                bucket = project.get("artifacts", {}).get(kind)
                if not bucket or not bucket.get("versions"):
                    continue
                active = self._artifact_by_version(bucket, bucket.get("active"))
                out.append({
                    "kind": kind,
                    "active_version": bucket.get("active"),
                    "approved_version": bucket.get("approved_version"),
                    "status": active.get("status") if active else None,
                    "version_count": len(bucket["versions"]),
                })
            return out

    # ---- sound-design plan (Phase 5.5) ------------------------------------
    def _sound_context(self, project: dict[str, Any]) -> dict[str, Any]:
        """Reference context for validation: scenes/shots, canon characters and
        the extracted dialogue lines (when a dialogue artifact exists)."""
        entry = self._artifact_entry(project, "dialogue")
        data = entry.get("data") if entry else None
        lines = data.get("lines", []) if isinstance(data, dict) else []
        return sound.ref_context(project, lines)

    def _sound_state(self, project: dict[str, Any]) -> tuple[dict | None, list]:
        entry = self._artifact_entry(project, "sound_plan")
        data = entry.get("data") if entry else None
        cues = data.get("cues") if isinstance(data, dict) else None
        return entry, cues if isinstance(cues, list) else []

    @staticmethod
    def _sound_cue_content(cue: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in cue.items() if k not in ("id", "created_at", "updated_at")}

    def _sound_content_digest(self, cues: list) -> str:
        return sound.plan_digest([self._sound_cue_content(c) for c in cues])

    def _sound_locked(self, project: dict[str, Any]) -> bool:
        bucket = project.get("artifacts", {}).get("sound_plan")
        if not bucket:
            return False
        active = self._artifact_by_version(bucket, bucket.get("active"))
        return bool(active and active.get("status") == "approved")

    def _sound_locked_result(self, project: dict[str, Any], message: str) -> dict[str, Any]:
        _, cues = self._sound_state(project)
        return {"status": "locked", "message": message,
                "report": sound.validate_plan(cues, self._sound_context(project))}

    @staticmethod
    def _sound_invalid(code: str, message: str) -> dict[str, Any]:
        return {"status": "invalid",
                "report": {"ok": False, "cue_count": 0, "warnings": [],
                           "errors": [{"code": code, "message": message}]}}

    def _sound_save(self, project: dict[str, Any], cues: list, *,
                    source: str = "user_edit") -> dict[str, Any]:
        """Append a new draft version of the sound plan (lock held by caller)."""
        self._ensure_artifacts(project)
        bucket = project["artifacts"].setdefault(
            "sound_plan", {"versions": [], "active": None, "approved_version": None})
        version = max((v["version"] for v in bucket["versions"]), default=0) + 1
        entry = {"version": version, "data": {"cues": cues}, "source": source,
                 "status": "draft", "created_at": _now()}
        bucket["versions"].append(entry)
        bucket["active"] = version
        project["updated_at"] = _now()
        self._write(project)
        return entry

    def get_sound_plan(self, project_id: str) -> dict | None:
        """Active sound plan plus its current validation report."""
        with self.lock:
            project = self._read(project_id)
            if project is None:
                return None
            entry, cues = self._sound_state(project)
            bucket = project.get("artifacts", {}).get("sound_plan") or {}
            versions = [{"version": v["version"], "source": v["source"],
                         "status": v["status"], "created_at": v["created_at"]}
                        for v in bucket.get("versions", [])]
            active_version = bucket.get("active")
            approved_version = bucket.get("approved_version")
        return {"kind": "sound_plan", "project_id": project_id, "cues": cues,
                "version": entry["version"] if entry else None,
                "status": entry["status"] if entry else None,
                "active_version": active_version,
                "approved_version": approved_version,
                "versions": versions,
                "report": sound.validate_plan(cues, self._sound_context(project))}

    def add_sound_cue(self, project_id: str, patch: Any) -> dict | None:
        """Add one cue to the draft plan (no new version when it already exists)."""
        data = sound.normalize_cue(patch)
        if data is None:
            return self._sound_invalid("invalid_cue",
                                       "Cue fields are missing, out of range or of the wrong type.")
        with self.lock:
            project = self._read(project_id)
            if project is None:
                return None
            if self._sound_locked(project):
                return self._sound_locked_result(project, "Sound plan is approved; unapprove it before editing.")
            _, cues = self._sound_state(project)
            if len(cues) >= sound.MAX_CUES:
                return self._sound_invalid("too_many_cues",
                                           f"A plan holds at most {sound.MAX_CUES} cues.")
            cue = {**sound.empty_cue(), **data,
                   "id": data.get("id") or uuid.uuid4().hex[:8],
                   "created_at": _now(), "updated_at": _now()}
            content = self._sound_cue_content(cue)
            for existing in cues:
                if self._sound_cue_content(existing) == content:
                    return {"status": "ok", "cue": existing, "idempotent": True,
                            "report": sound.validate_plan(cues, self._sound_context(project))}
            candidate = cues + [cue]
            report = sound.validate_plan(candidate, self._sound_context(project))
            if not report["ok"]:
                return {"status": "invalid", "report": report}
            self._sound_save(project, candidate)
            return {"status": "ok", "cue": cue, "idempotent": False, "report": report}

    def update_sound_cue(self, project_id: str, cue_id: str, patch: Any) -> dict | None:
        """Partial update of one cue; an identical result adds no new version."""
        data = sound.normalize_cue(patch, partial=True)
        if data is None:
            return self._sound_invalid("invalid_cue",
                                       "Cue fields are out of range or of the wrong type.")
        with self.lock:
            project = self._read(project_id)
            if project is None:
                return None
            if self._sound_locked(project):
                return self._sound_locked_result(project, "Sound plan is approved; unapprove it before editing.")
            _, cues = self._sound_state(project)
            existing = next((c for c in cues if c.get("id") == cue_id), None)
            if existing is None:
                return {"status": "missing"}
            merged = {**existing, **data, "updated_at": _now()}
            if self._sound_cue_content(merged) == self._sound_cue_content(existing):
                return {"status": "ok", "cue": existing, "idempotent": True,
                        "report": sound.validate_plan(cues, self._sound_context(project))}
            candidate = [merged if c.get("id") == cue_id else c for c in cues]
            report = sound.validate_plan(candidate, self._sound_context(project))
            if not report["ok"]:
                return {"status": "invalid", "report": report}
            self._sound_save(project, candidate)
            return {"status": "ok", "cue": merged, "idempotent": False, "report": report}

    def delete_sound_cue(self, project_id: str, cue_id: str) -> dict | None:
        with self.lock:
            project = self._read(project_id)
            if project is None:
                return None
            if self._sound_locked(project):
                return self._sound_locked_result(project, "Sound plan is approved; unapprove it before editing.")
            _, cues = self._sound_state(project)
            if not any(c.get("id") == cue_id for c in cues):
                return {"status": "missing"}
            candidate = [c for c in cues if c.get("id") != cue_id]
            self._sound_save(project, candidate)
            return {"status": "ok", "deleted": cue_id,
                    "report": sound.validate_plan(candidate, self._sound_context(project))}

    def save_sound_plan(self, project_id: str, payload: Any) -> dict | None:
        """Create or replace the plan from a whole ``{"cues": [...]}`` payload.

        An identical re-save is idempotent: no new version and no duplicate cue.
        """
        plan = sound.normalize_plan(payload)
        if plan is None:
            return self._sound_invalid("invalid_plan",
                                       f"Plan must be {{\"cues\": [...]}} with at most {sound.MAX_CUES} valid cues.")
        cues = [{**sound.empty_cue(), **cue,
                 "id": cue.get("id") or uuid.uuid4().hex[:8]} for cue in plan["cues"]]
        with self.lock:
            project = self._read(project_id)
            if project is None:
                return None
            if self._sound_locked(project):
                return self._sound_locked_result(project, "Sound plan is approved; unapprove it before editing.")
            entry, current = self._sound_state(project)
            report = sound.validate_plan(cues, self._sound_context(project))
            if not report["ok"]:
                return {"status": "invalid", "report": report}
            if entry and self._sound_content_digest(current) == self._sound_content_digest(cues):
                return {"status": "ok", "version": entry["version"], "idempotent": True,
                        "cues": current, "report": report}
            new_entry = self._sound_save(project, cues)
            return {"status": "ok", "version": new_entry["version"], "idempotent": False,
                    "cues": cues, "report": report}

    def validate_sound_plan(self, project_id: str, payload: Any = None) -> dict | None:
        """Dry-run validation of the stored plan or a submitted cues list."""
        with self.lock:
            project = self._read(project_id)
            if project is None:
                return None
            if payload is None:
                _, cues = self._sound_state(project)
            else:
                plan = sound.normalize_plan(payload)
                if plan is None:
                    return self._sound_invalid(
                        "invalid_plan",
                        f"Plan must be {{\"cues\": [...]}} with at most {sound.MAX_CUES} valid cues.")
                cues = plan["cues"]
        report = sound.validate_plan(cues, self._sound_context(project))
        return {"status": "ok" if report["ok"] else "invalid", "report": report}

    # ---- scene breakdown application -------------------------------------
    def apply_breakdown(self, project_id: str) -> dict | None:
        """Append scenes from the active scene_breakdown artifact.

        Existing scenes (and their shots/approvals) are never deleted or
        reordered by this — approved scenes stay stable. Returns counts.
        """
        with self.lock:
            project = self._read(project_id)
            if project is None:
                return None
            bucket = project.get("artifacts", {}).get("scene_breakdown")
            active = self._artifact_by_version(bucket, bucket.get("active")) if bucket else None
            if active is None or active.get("status") != "approved":
                return None
            scenes = active["data"].get("scenes") if isinstance(active["data"], dict) else None
            if not isinstance(scenes, list):
                return None
            added = 0
            for sc in scenes:
                scene = {
                    "id": uuid.uuid4().hex[:8],
                    "order": len(project["scenes"]),
                    "title": str(sc.get("title") or sc.get("slugline") or f"Scene {len(project['scenes']) + 1}"),
                    "bible_refs": json.dumps(sc.get("characters", [])),
                    "breakdown": sc,
                    "shots": [],
                }
                project["scenes"].append(scene)
                added += 1
            project["updated_at"] = _now()
            self._write(project)
            return {"scenes_added": added, "scene_count": len(project["scenes"])}

    # ---- helpers ---------------------------------------------------------
    @staticmethod
    def _find_scene(project: dict[str, Any] | None, scene_id: str) -> dict[str, Any] | None:
        if project is None:
            return None
        return next((s for s in project["scenes"] if s["id"] == scene_id), None)
