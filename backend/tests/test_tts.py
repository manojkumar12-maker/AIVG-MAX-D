"""Phase 5.4 tests: local TTS takes on dialogue lines (JobManager integration)."""
import json

import pytest
from fastapi.testclient import TestClient

from backend.adapter import dialogue as dialogue_mod
from backend.adapter import films as films_mod


@pytest.fixture()
def store(tmp_path):
    return films_mod.FilmStore(root=tmp_path / "films")


def seed_dialogue_project(store, pid):
    """Approved screenplay + applied breakdown + canon + extracted draft line."""
    store.add_version(pid, "screenplay", {
        "title": "T", "logline": "L",
        "scenes": [{"number": 1, "slugline": "INT. HUT - NIGHT", "location": "Hut",
                    "interior_exterior": "INT", "time_of_day": "NIGHT",
                    "summary": 'Mara says: "We leave at dawn."',
                    "purpose": "", "characters": ["Mara"], "mood": "tense",
                    "estimated_duration_seconds": 30, "story_beat": "a",
                    "continuity_notes": ""}]})
    store.set_artifact_status(pid, "screenplay", "approved")
    store.add_version(pid, "scene_breakdown", {
        "scenes": [{"number": 1, "slugline": "INT. HUT - NIGHT", "location": "Hut",
                    "characters": ["Mara"], "summary": "setup", "props": [],
                    "wardrobe": [], "shooting_notes": "", "warnings": []}]})
    store.set_artifact_status(pid, "scene_breakdown", "approved")
    store.apply_breakdown(pid)
    store.update_film_continuity(pid, {"characters": [
        {"id": "mara", "name": "Mara", "appearance": "grey coat"}]})
    sp = store.get_artifact(pid, "screenplay")
    verified, _ = dialogue_mod.verify_and_resolve(
        [{"scene_number": 1, "speaker_name": "Mara", "text": "We leave at dawn.",
          "line_type": "dialogue", "delivery_note": "", "emotion": ""}],
        sp["data"], [{"id": "mara", "name": "Mara"}])
    entry = store.replace_dialogue(pid, sp["version"], verified)
    return entry["data"]["lines"][0]["id"]


@pytest.fixture()
def project(store):
    p = store.create("TTS film")
    line_id = seed_dialogue_project(store, p["id"])
    return p["id"], line_id


def test_submit_and_attach_flow(store, project):
    pid, line_id = project
    gen = store.submit_dialogue_generation(pid, line_id, "job-1", {"engine": "local"})
    assert gen["status"] == "submitted"

    out = store.attach_dialogue_output(pid, line_id, "job-1", "completed",
                                       output={"filename": "tts_01.wav"})
    assert out["status"] == "completed"
    takes = store.get_dialogue_line_takes(pid, line_id)
    assert len(takes["takes"]) == 1 and takes["takes"][0]["filename"] == "tts_01.wav"
    assert takes["takes"][0]["selected"] is False

    # idempotent attach: no duplicate take
    store.attach_dialogue_output(pid, line_id, "job-1", "completed",
                                 output={"filename": "tts_01.wav"})
    assert len(store.get_dialogue_line_takes(pid, line_id)["takes"]) == 1


def test_failed_job_never_creates_take(store, project):
    pid, line_id = project
    store.submit_dialogue_generation(pid, line_id, "job-f", {})
    store.attach_dialogue_output(pid, line_id, "job-f", "failed", error="OOM")
    takes = store.get_dialogue_line_takes(pid, line_id)
    assert takes["takes"] == []
    assert takes["generations"][0]["status"] == "failed"
    assert takes["generations"][0]["error"] == "OOM"


def test_select_take_explicit_only(store, project):
    pid, line_id = project
    store.submit_dialogue_generation(pid, line_id, "j1", {})
    store.attach_dialogue_output(pid, line_id, "j1", "completed", {"filename": "a.wav"})
    store.submit_dialogue_generation(pid, line_id, "j2", {})
    store.attach_dialogue_output(pid, line_id, "j2", "completed", {"filename": "b.wav"})
    takes = store.get_dialogue_line_takes(pid, line_id)["takes"]
    # nothing selected until explicitly chosen, even after new takes
    assert all(not t["selected"] for t in takes)
    store.select_dialogue_take(pid, line_id, takes[0]["id"])
    # a new take must not silently move the selection
    store.submit_dialogue_generation(pid, line_id, "j3", {})
    store.attach_dialogue_output(pid, line_id, "j3", "completed", {"filename": "c.wav"})
    selected = [t for t in store.get_dialogue_line_takes(pid, line_id)["takes"] if t["selected"]]
    assert len(selected) == 1 and selected[0]["filename"] == "a.wav"


def test_approved_dialogue_blocks_new_generation_but_records_outcome(store, project):
    pid, line_id = project
    store.submit_dialogue_generation(pid, line_id, "j0", {})
    store.set_artifact_status(pid, "dialogue", "approved")
    assert store.submit_dialogue_generation(pid, line_id, "j9", {}) is None
    # an already-submitted job still records its outcome on the approved artifact
    out = store.attach_dialogue_output(pid, line_id, "j0", "completed", {"filename": "x.wav"})
    assert out["status"] == "completed"
    assert len(store.get_dialogue_line_takes(pid, line_id)["takes"]) == 1


def test_unknown_line_or_job_rejected(store, project):
    pid, _ = project
    assert store.submit_dialogue_generation(pid, "zzz", "j", {}) is None
    assert store.attach_dialogue_output(pid, "zzz", "j", "completed") is None
    pid2, line_id = project
    store.submit_dialogue_generation(pid2, line_id, "job-x", {})
    assert store.attach_dialogue_output(pid2, line_id, "other-job", "completed") is None
    takes = store.get_dialogue_line_takes(pid2, line_id)["takes"]
    assert store.select_dialogue_take(pid2, line_id, "nope") is None
    assert all(not t["selected"] for t in takes)


@pytest.fixture()
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("OGAI_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("OGAI_SESSION_TOKEN", "testtoken")
    monkeypatch.setenv("OGAI_RATE_LIMIT", "1000/60")
    monkeypatch.setenv("OGAI_LLM_PROVIDER", "mock")
    from backend.adapter import config, llm, main
    importlib_reload(config, main)
    llm.reset_provider()
    yield TestClient(main.app)
    llm.reset_provider()


def importlib_reload(config, main):
    import importlib
    importlib.reload(config)
    importlib.reload(main)


def H():
    return {"X-Session-Token": "testtoken"}


def test_tts_api_roundtrip_without_audio_workflow(client, monkeypatch):
    from backend.adapter import main
    pid = client.post("/api/films", json={"title": "Api tts"}, headers=H()).json()["id"]
    line_id = seed_dialogue_project(main.films, pid)

    # Phase 5.6 ships audio_chatterbox_tts; remove audio workflows to exercise
    # the original guard: no audio workflow registered -> clear 404, not a fake success
    monkeypatch.setattr(main.registry, "workflows",
                        {k: w for k, w in main.registry.workflows.items()
                         if w.meta["type"] != "audio"})
    client.post(f"/api/films/{pid}/dialogue/lines/{line_id}/generate", headers=H())

    r = client.post(f"/api/films/{pid}/dialogue/lines/{line_id}/generate",
                    headers=H(), json={})
    assert r.status_code == 404
    body = r.json()
    detail = body.get("detail", body)
    assert "audio workflow" in json.dumps(body)

    assert client.get(f"/api/films/{pid}/dialogue/lines/{line_id}/takes",
                      headers=H()).json()["takes"] == []
    assert client.get(f"/api/films/{pid}/dialogue/lines/{line_id}/takes").status_code == 401
    assert client.post(f"/api/films/{pid}/dialogue/lines/{line_id}/takes/zz/select",
                       headers=H()).status_code == 404


def test_tts_generate_and_attach_with_fake_workflow(client, monkeypatch, tmp_path):
    """With a registered audio workflow and a completed TTS job, the attach
    chain works end to end through the existing job/type contract."""
    from backend.adapter import main as main_mod
    pid = client.post("/api/films", json={"title": "Api tts2"}, headers=H()).json()["id"]
    line_id = seed_dialogue_project(main_mod.films, pid)

    # Directly exercise the store + attach contract end to end via the API
    gen = main_mod.films.submit_dialogue_generation(pid, line_id, "job-tts-1", {})
    assert gen is not None
    r = client.post(f"/api/films/{pid}/dialogue/lines/{line_id}/generations/job-tts-1/attach",
                    headers=H())
    # job not in the real JobManager -> 404 (must use the real queue)
    assert r.status_code == 404

    # wrong job type rejected
    class FakeImgJob:
        type, status, outputs, error = "image", "completed", [{"filename": "x.png"}], None
    monkeypatch.setattr(main_mod.jobs, "get", lambda job_id: FakeImgJob() if job_id == "img-1" else None)
    r = client.post(f"/api/films/{pid}/dialogue/lines/{line_id}/generations/img-1/attach",
                    headers=H())
    body = r.json()
    assert r.status_code == 422 and "TTS" in json.dumps(body)

    # happy path: real-shaped completed TTS job
    class FakeTtsJob:
        type, status, outputs, error = "tts", "completed", [{"filename": "tts_out.wav",
                                                             "url": "/api/output/tts_out.wav"}], None
    monkeypatch.setattr(main_mod.jobs, "get", lambda job_id: FakeTtsJob() if job_id == "tts-1" else None)
    main_mod.films.submit_dialogue_generation(pid, line_id, "tts-1", {})
    r = client.post(f"/api/films/{pid}/dialogue/lines/{line_id}/generations/tts-1/attach",
                    headers=H())
    assert r.status_code == 200, r.text
    takes = client.get(f"/api/films/{pid}/dialogue/lines/{line_id}/takes",
                       headers=H()).json()["takes"]
    assert takes and takes[0]["filename"] == "tts_out.wav"

    # explicit selection
    r = client.post(f"/api/films/{pid}/dialogue/lines/{line_id}/takes/{takes[0]['id']}/select",
                    headers=H())
    assert r.status_code == 200 and r.json()["take"]["selected"] is True
