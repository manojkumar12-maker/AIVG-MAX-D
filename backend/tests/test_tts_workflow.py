"""Phase 5.6 tests: the audio_chatterbox_tts workflow makes the TTS route
work end to end when the workflow (nodes + model) is installed, and keeps
unavailable dependencies clearly reported (400 with install hint) when not."""
import pytest
from fastapi.testclient import TestClient

from backend.adapter import workflows as workflows_mod
from backend.tests.test_tts import seed_dialogue_project


def test_tts_workflow_template_registered_and_valid():
    wf = workflows_mod.WorkflowRegistry().get("audio_chatterbox_tts")
    assert wf.meta["type"] == "audio"
    assert wf.meta["mode"] == "text-to-speech"
    assert wf.meta["requires_model"] == "chatterbox_tts"
    # the referenced model exists in the registry
    from backend.adapter import models_registry
    assert models_registry.MODEL_BY_ID[wf.meta["requires_model"]]["type"] == "audio"


def test_tts_render_maps_prompt_seed_temperature():
    wf = workflows_mod.WorkflowRegistry().get("audio_chatterbox_tts")
    graph = wf.render({"prompt": "We leave at dawn.", "seed": 7,
                       "temperature": 0.6, "frames": 16}, {})
    assert graph["1"]["class_type"] == "FL_ChatterboxTTSNode"
    assert graph["1"]["inputs"]["text"] == "We leave at dawn."
    assert graph["1"]["inputs"]["seed"] == 7
    assert graph["1"]["inputs"]["temperature"] == 0.6
    # unmapped params must not leak into the graph
    assert "frames" not in graph["1"]["inputs"]
    assert graph["2"]["class_type"] == "SaveAudio"
    assert graph["2"]["inputs"]["audio"] == ["1", 0]


@pytest.fixture()
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("OGAI_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("OGAI_SESSION_TOKEN", "testtoken")
    monkeypatch.setenv("OGAI_RATE_LIMIT", "1000/60")
    monkeypatch.setenv("OGAI_LLM_PROVIDER", "mock")
    from backend.adapter import config, llm, main
    import importlib
    importlib.reload(config)
    importlib.reload(main)
    llm.reset_provider()
    yield monkeypatch, TestClient(main.app)
    llm.reset_provider()


def H():
    return {"X-Session-Token": "testtoken"}


def _patch_installed(monkeypatch, main):
    """Mock ComfyUI: chatterbox model present + TTS nodes in the catalog."""
    from backend.adapter import models_registry

    async def fake_models_payload():
        for m in models_registry.MODELS:
            m["installed"] = m["id"] == "chatterbox_tts"
        return {"models": models_registry.MODELS}

    async def fake_object_info():
        return {
            "FL_ChatterboxTTSNode": {"input": {"required": {}}},
            "SaveAudio": {"input": {"required": {}}},
        }

    async def fake_gpu_info():
        return {"vram_total": 24 * 1024 ** 3, "comfyui_online": True}

    async def offline():
        return False

    async def no_models():
        return {}

    async def fake_list_models():
        return {"chatterbox": ["ve.safetensors"]}

    monkeypatch.setattr(main, "_models_payload", fake_models_payload)
    monkeypatch.setattr(main.comfy, "is_online", offline)
    monkeypatch.setattr(main.comfy, "object_info", fake_object_info)
    monkeypatch.setattr(main.comfy, "list_models", fake_list_models)
    monkeypatch.setattr(main, "_gpu_info", fake_gpu_info)


def test_tts_route_end_to_end_when_installed(client):
    monkeypatch, client = client
    from backend.adapter import main
    _patch_installed(monkeypatch, main)

    pid = client.post("/api/films", json={"title": "TTS e2e"}, headers=H()).json()["id"]
    line_id = seed_dialogue_project(main.films, pid)
    r = client.post(f"/api/films/{pid}/dialogue/lines/{line_id}/generate",
                    headers=H(), json={"seed": 7})
    assert r.status_code == 200, r.text
    body = r.json()
    job = main.jobs.get(body["job_id"])
    assert job is not None and job.type == "tts"
    graph = job.params["_graph"]
    assert graph["1"]["class_type"] == "FL_ChatterboxTTSNode"
    assert graph["1"]["inputs"]["text"] == "We leave at dawn."
    assert graph["1"]["inputs"]["seed"] == 7
    # the generation is recorded on the line's take history
    takes = main.films.get_dialogue_line_takes(pid, line_id)
    assert takes["generations"][-1]["job_id"] == body["job_id"]
    assert takes["takes"] == []  # no take until the job completes and attaches


def test_tts_route_reports_missing_model_clearly(client):
    monkeypatch, client = client
    from backend.adapter import main
    _patch_installed(monkeypatch, main)

    async def not_installed():
        for m in main.models_registry.MODELS:
            m["installed"] = False
        return {"models": main.models_registry.MODELS}

    async def empty_list_models():
        return {}

    monkeypatch.setattr(main, "_models_payload", not_installed)
    monkeypatch.setattr(main.comfy, "list_models", empty_list_models)

    pid = client.post("/api/films", json={"title": "TTS missing"}, headers=H()).json()["id"]
    line_id = seed_dialogue_project(main.films, pid)
    r = client.post(f"/api/films/{pid}/dialogue/lines/{line_id}/generate",
                    headers=H(), json={})
    assert r.status_code == 400, r.text
    err = r.json()["error"]
    assert err["code"] == "missing_model"
    assert "chatterbox" in err["hint"].lower()
