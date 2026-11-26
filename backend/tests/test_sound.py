"""Phase 5.5 tests: sound-design plan (validation, lifecycle, API, security).

Covers the cue types and bounds, reference integrity against scenes/shots,
canon characters and extracted dialogue lines, the draft/version/approval/lock
lifecycle, idempotency, API auth and project isolation, and that the Phase 5.2
``project.audio.cues`` list and the dialogue artifact are never modified.
"""
import importlib
import uuid

import pytest
from fastapi.testclient import TestClient

from backend.adapter import films as films_mod
from backend.adapter import sound as sound_mod


# ---- fixtures ---------------------------------------------------------------

@pytest.fixture()
def store(tmp_path):
    return films_mod.FilmStore(root=tmp_path / "films")


def make_project(store):
    """Project with one scene, one shot, one canon character and one dialogue line."""
    pid = store.create("Sound Designers").get("id")
    store.add_version(pid, "scene_breakdown", {
        "scenes": [{"number": 1, "slugline": "INT. HUT - NIGHT", "location": "Hut",
                    "characters": ["Mara"], "summary": "rain on the roof"}]})
    store.set_artifact_status(pid, "scene_breakdown", "approved")
    store.apply_breakdown(pid)
    scene = store.get(pid)["scenes"][0]
    shot = store.add_shot(pid, scene["id"], "Mara at the window")
    continuity = store.update_film_continuity(pid, {
        "characters": [{"name": "Mara", "appearance": "tall, red scarf"}]})
    character_id = continuity["characters"][0]["id"]
    store.add_version(pid, "dialogue", {"lines": [
        {"id": "l1", "scene_id": scene["id"], "shot_id": shot["id"],
         "character_id": character_id, "text": "We leave at dawn.", "status": "draft"}]})
    return {"id": pid, "scene_id": scene["id"], "shot_id": shot["id"],
            "character_id": character_id, "line_id": "l1"}


def cue(**over):
    data = {"type": "ambience", "name": "Rain on a tin roof", "scene_id": "s1"}
    data.update(over)
    return data


# ---- pure validation --------------------------------------------------------

def test_cue_types_and_bounds_are_enforced():
    for cue_type in sound_mod.CUE_TYPES:
        assert sound_mod.normalize_cue({"type": cue_type, "name": "x"})["type"] == cue_type
    assert sound_mod.normalize_cue({"type": "laser", "name": "x"}) is None
    assert sound_mod.normalize_cue({"type": "sfx"}) is None
    assert sound_mod.normalize_cue({"type": "sfx", "name": "   "}) is None
    assert sound_mod.normalize_cue({"type": "sfx", "name": "x", "intensity": 11}) is None
    assert sound_mod.normalize_cue({"type": "sfx", "name": "x", "intensity": -1}) is None
    assert sound_mod.normalize_cue({"type": "sfx", "name": "x", "intensity": True}) is None
    assert sound_mod.normalize_cue({"type": "sfx", "name": "x", "duration_seconds": 0}) is None
    assert sound_mod.normalize_cue({"type": "sfx", "name": "x", "duration_seconds": 3601}) is None
    assert sound_mod.normalize_cue({"type": "sfx", "name": "x", "duration_seconds": 2.5})["duration_seconds"] == 2.5
    assert sound_mod.normalize_cue({"type": "sfx", "name": "x", "status": "cut"}) is None
    assert sound_mod.normalize_cue({"type": "sfx", "name": "x", "description": {"a": 1}}) is None
    assert sound_mod.normalize_cue({"type": "sfx", "name": "x", "notes": ["n"]}) is None


def test_partial_patch_touches_only_given_fields():
    patch = sound_mod.normalize_cue({"intensity": 2}, partial=True)
    assert patch == {"intensity": 2}
    assert sound_mod.normalize_cue({"name": ""}, partial=False) is None
    assert sound_mod.normalize_cue({"name": ""}, partial=True) is None


def test_reference_integrity_and_shot_scene_mismatch():
    context = sound_mod.ref_context({
        "scenes": [{"id": "s1", "shots": [{"id": "sh1"}]}, {"id": "s2", "shots": []}],
        "continuity": {"characters": [{"id": "c1", "name": "Mara"}]},
    }, [{"id": "l1"}])
    report = sound_mod.validate_plan([
        cue(scene_id="sX"),
        cue(scene_id="s1", shot_id="sh2"),
        cue(scene_id="s1", character_id="cX"),
        cue(scene_id="s1", dialogue_line_id="lX"),
        cue(scene_id="s1", shot_id="sh1", character_id="c1", dialogue_line_id="l1"),
    ], context)
    codes = [e["code"] for e in report["errors"]]
    assert codes == ["unknown_scene", "shot_scene_mismatch", "unknown_character",
                     "unknown_dialogue_line"]
    assert report["cue_count"] == 5


def test_shot_without_scene_and_duplicate_ids_and_film_wide_warning():
    context = sound_mod.ref_context({"scenes": [{"id": "s1", "shots": []}]})
    report = sound_mod.validate_plan([
        cue(scene_id="", shot_id="sh1", name="a", id="same"),
        cue(scene_id="", name="b", id="same"),
    ], context)
    codes = [e["code"] for e in report["errors"]]
    assert codes == ["shot_without_scene", "duplicate_cue_id"]
    assert [w["code"] for w in report["warnings"]] == ["no_scene", "no_scene"]


# ---- store lifecycle --------------------------------------------------------

def test_empty_plan_then_add_cue_creates_draft_version(store):
    p = make_project(store)
    plan = store.get_sound_plan(p["id"])
    assert plan["cues"] == [] and plan["version"] is None and plan["status"] is None

    result = store.add_sound_cue(p["id"], cue(scene_id=p["scene_id"]))
    assert result["status"] == "ok" and result["idempotent"] is False
    plan = store.get_sound_plan(p["id"])
    assert plan["version"] == 1 and plan["status"] == "draft"
    assert [c["name"] for c in plan["cues"]] == ["Rain on a tin roof"]
    assert plan["report"]["ok"] is True


def test_repeated_identical_add_never_duplicates_the_cue(store):
    p = make_project(store)
    first = store.add_sound_cue(p["id"], cue(scene_id=p["scene_id"]))
    again = store.add_sound_cue(p["id"], cue(scene_id=p["scene_id"]))
    assert again["idempotent"] is True
    assert again["cue"]["id"] == first["cue"]["id"]
    plan = store.get_sound_plan(p["id"])
    assert len(plan["cues"]) == 1 and plan["version"] == 1


def test_update_is_partial_versions_and_identical_update_is_a_noop(store):
    p = make_project(store)
    created = store.add_sound_cue(p["id"], cue(scene_id=p["scene_id"], description="d"))["cue"]
    updated = store.update_sound_cue(p["id"], created["id"], {"intensity": 8})
    assert updated["status"] == "ok"
    assert updated["cue"]["intensity"] == 8
    assert updated["cue"]["name"] == created["name"]
    assert updated["cue"]["description"] == "d"
    assert store.get_sound_plan(p["id"])["version"] == 2

    same = store.update_sound_cue(p["id"], created["id"], {"intensity": 8})
    assert same["idempotent"] is True
    assert store.get_sound_plan(p["id"])["version"] == 2


def test_delete_removes_only_the_target_cue(store):
    p = make_project(store)
    a = store.add_sound_cue(p["id"], cue(scene_id=p["scene_id"], name="a"))["cue"]
    b = store.add_sound_cue(p["id"], cue(scene_id=p["scene_id"], name="b"))["cue"]
    assert store.delete_sound_cue(p["id"], a["id"])["status"] == "ok"
    assert [c["id"] for c in store.get_sound_plan(p["id"])["cues"]] == [b["id"]]
    assert store.delete_sound_cue(p["id"], a["id"])["status"] == "missing"


def test_whole_plan_save_replaces_and_identical_resave_adds_no_version(store):
    p = make_project(store)
    payload = {"cues": [cue(scene_id=p["scene_id"], name="a"),
                        cue(scene_id=p["scene_id"], name="b", type="music")]}
    saved = store.save_sound_plan(p["id"], payload)
    assert saved["status"] == "ok" and saved["version"] == 1 and saved["idempotent"] is False
    again = store.save_sound_plan(p["id"], payload)
    assert again["idempotent"] is True and again["version"] == 1
    assert len(store.get_sound_plan(p["id"])["cues"]) == 2


def test_approved_plan_is_locked_until_unapproved(store):
    p = make_project(store)
    store.add_sound_cue(p["id"], cue(scene_id=p["scene_id"]))
    store.set_artifact_status(p["id"], "sound_plan", "approved")
    plan = store.get_sound_plan(p["id"])
    assert plan["status"] == "approved"

    assert store.add_sound_cue(p["id"], cue(scene_id=p["scene_id"], name="x"))["status"] == "locked"
    assert store.save_sound_plan(p["id"], {"cues": []})["status"] == "locked"
    cue_id = plan["cues"][0]["id"]
    assert store.update_sound_cue(p["id"], cue_id, {"name": "x"})["status"] == "locked"
    assert store.delete_sound_cue(p["id"], cue_id)["status"] == "locked"
    assert store.get_sound_plan(p["id"])["cues"][0]["name"] == "Rain on a tin roof"

    store.set_artifact_status(p["id"], "sound_plan")
    assert store.update_sound_cue(p["id"], cue_id, {"name": "x"})["status"] == "ok"


def test_invalid_reference_is_rejected_and_nothing_is_written(store):
    p = make_project(store)
    store.add_sound_cue(p["id"], cue(scene_id=p["scene_id"]))
    before = store.get_sound_plan(p["id"])
    bad = store.add_sound_cue(p["id"], cue(scene_id="sX"))
    assert bad["status"] == "invalid"
    assert [e["code"] for e in bad["report"]["errors"]] == ["unknown_scene"]
    after = store.get_sound_plan(p["id"])
    assert after["version"] == before["version"]
    assert after["cues"] == before["cues"]


def test_plan_versions_are_kept_for_history(store):
    p = make_project(store)
    c = store.add_sound_cue(p["id"], cue(scene_id=p["scene_id"]))["cue"]
    store.update_sound_cue(p["id"], c["id"], {"name": "Rain, heavier"})
    plan = store.get_sound_plan(p["id"])
    assert [v["version"] for v in plan["versions"]] == [1, 2]
    assert plan["version"] == 2


def test_sound_plan_never_touches_phase_5_2_audio_or_dialogue(store):
    p = make_project(store)
    store.add_cue(p["id"], {"category": "music", "description": "End credits theme"})
    audio_before = store.get_audio(p["id"])["cues"]
    dialogue_before = store.get_dialogue(p["id"])["lines"]

    created = store.add_sound_cue(p["id"], cue(scene_id=p["scene_id"]))["cue"]
    store.update_sound_cue(p["id"], created["id"], {"intensity": 3})
    store.delete_sound_cue(p["id"], created["id"])
    assert store.save_sound_plan(p["id"], {"cues": []})["status"] == "ok"

    audio = store.get_audio(p["id"])
    assert audio["cues"] == audio_before
    assert "sound_plan" not in audio
    assert store.get_dialogue(p["id"])["lines"] == dialogue_before
    assert store.get_sound_plan(p["id"])["cues"] == []


# ---- API -------------------------------------------------------------------

@pytest.fixture()
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("OGAI_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("OGAI_SESSION_TOKEN", "testtoken")
    monkeypatch.setenv("OGAI_RATE_LIMIT", "1000/60")
    monkeypatch.setenv("OGAI_LLM_PROVIDER", "mock")
    from backend.adapter import config, llm, main
    importlib.reload(config)
    importlib.reload(main)
    llm.reset_provider()
    yield TestClient(main.app)
    llm.reset_provider()


def H():
    return {"X-Session-Token": "testtoken"}


def api_project(client):
    pid = client.post("/api/films", json={"title": "API Sound"}, headers=H()).json()["id"]
    scene = {"number": 1, "slugline": "INT. HUT - NIGHT", "location": "Hut",
             "characters": ["Mara"], "summary": "rain"}
    store = films_mod.FilmStore()
    store.add_version(pid, "scene_breakdown", {"scenes": [scene]})
    store.set_artifact_status(pid, "scene_breakdown", "approved")
    store.apply_breakdown(pid)
    return pid, store.get(pid)["scenes"][0]["id"]


def test_sound_endpoints_require_auth(client):
    pid, _ = api_project(client)
    assert client.get(f"/api/films/{pid}/sound-plan").status_code == 401
    assert client.put(f"/api/films/{pid}/sound-plan", json={"cues": []}).status_code == 401
    assert client.post(f"/api/films/{pid}/sound-plan/cues", json=cue()).status_code == 401
    assert client.put(f"/api/films/{pid}/sound-plan/cues/x", json={"name": "y"}).status_code == 401
    assert client.delete(f"/api/films/{pid}/sound-plan/cues/x").status_code == 401
    assert client.post(f"/api/films/{pid}/sound-plan/validate", json={"cues": []}).status_code == 401


def test_sound_api_lifecycle_and_locking(client):
    pid, scene_id = api_project(client)

    r = client.post(f"/api/films/{pid}/sound-plan/cues", headers=H(), json=cue(scene_id=scene_id))
    assert r.status_code == 200, r.text
    cue_id = r.json()["cue"]["id"]

    plan = client.get(f"/api/films/{pid}/sound-plan", headers=H()).json()
    assert plan["version"] == 1 and plan["status"] == "draft"
    assert plan["report"]["ok"] is True

    r = client.put(f"/api/films/{pid}/sound-plan/cues/{cue_id}", headers=H(), json={"intensity": 7})
    assert r.status_code == 200 and r.json()["cue"]["intensity"] == 7

    r = client.post(f"/api/films/{pid}/artifacts/sound_plan/approve", headers=H())
    assert r.status_code == 200, r.text
    r = client.post(f"/api/films/{pid}/sound-plan/cues", headers=H(), json=cue(scene_id=scene_id, name="x"))
    assert r.status_code == 409 and r.json()["error"] == "sound_plan_locked"
    assert client.delete(f"/api/films/{pid}/sound-plan/cues/{cue_id}", headers=H()).status_code == 409

    r = client.post(f"/api/films/{pid}/artifacts/sound_plan/unapprove", headers=H())
    assert r.status_code == 200, r.text
    assert client.delete(f"/api/films/{pid}/sound-plan/cues/{cue_id}", headers=H()).status_code == 200

    assert client.put(f"/api/films/{pid}/sound-plan/cues/nope", headers=H(),
                      json={"name": "y"}).status_code == 404
    assert client.get("/api/films/nope/sound-plan", headers=H()).status_code == 404
    assert client.post("/api/films/nope/sound-plan/cues", headers=H(), json=cue()).status_code == 404


def test_sound_api_422_on_bad_reference_and_shape(client):
    pid, scene_id = api_project(client)
    r = client.post(f"/api/films/{pid}/sound-plan/cues", headers=H(),
                    json={"type": "sfx", "name": "Door", "scene_id": "sX"})
    assert r.status_code == 422
    body = r.json()
    assert body["error"] == "sound_plan_invalid"
    assert [p["code"] for p in body["problems"]] == ["unknown_scene"]

    r = client.post(f"/api/films/{pid}/sound-plan/cues", headers=H(), json={"type": "nope", "name": "x"})
    assert r.status_code == 422
    assert client.get(f"/api/films/{pid}/sound-plan", headers=H()).json()["cues"] == []


def test_validate_endpoint_is_a_dry_run_and_isolated(client):
    pid, scene_id = api_project(client)
    other_pid, _ = api_project(client)
    r = client.post(f"/api/films/{pid}/sound-plan/validate", headers=H(),
                    json={"cues": [cue(scene_id=scene_id)]})
    assert r.status_code == 200 and r.json()["report"]["ok"] is True
    assert client.get(f"/api/films/{pid}/sound-plan", headers=H()).json()["cues"] == []

    created = client.post(f"/api/films/{pid}/sound-plan/cues", headers=H(),
                          json=cue(scene_id=scene_id)).json()["cue"]
    r = client.put(f"/api/films/{other_pid}/sound-plan/cues/{created['id']}", headers=H(),
                   json={"name": "hijack"})
    assert r.status_code == 404
    assert client.get(f"/api/films/{pid}/sound-plan", headers=H()).json()["cues"][0]["name"] != "hijack"


def test_approval_refuses_an_invalid_stored_plan(client):
    pid, _ = api_project(client)
    store = films_mod.FilmStore()
    store.add_version(pid, "sound_plan", {"cues": [
        {**sound_mod.empty_cue(), "id": "c1", "type": "nyan", "name": "bad", "scene_id": ""}]})
    r = client.post(f"/api/films/{pid}/artifacts/sound_plan/approve", headers=H())
    assert r.status_code == 422
    assert r.json()["error"] == "sound_plan_invalid"
    assert client.get(f"/api/films/{pid}/artifacts/sound_plan", headers=H()).json()["status"] == "draft"
