"""Guards against drift between the registry, workflow templates and notebook.

These catch the class of bug where the notebook downloads a file name/folder that
the registry or ComfyUI template does not expect, which surfaces as "model not
installed" or a ComfyUI execution error even after a successful download.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from backend.adapter import models_registry
from backend.adapter.workflows import WorkflowRegistry

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_DIR = REPO_ROOT / "backend" / "workflows"
NOTEBOOK = REPO_ROOT / "notebooks" / "OpenGenerativeAI_Colab.ipynb"


def test_workflow_model_file_matches_registry():
    registry = WorkflowRegistry()
    for wf in registry.all():
        model = models_registry.MODEL_BY_ID.get(wf.meta.get("requires_model"))
        mapping = wf.meta.get("param_map", {}).get("model")
        if not model or not mapping:
            continue
        value = wf.template[mapping["node"]]["inputs"][mapping["field"]]
        expected = models_registry.model_files(model)[0].split("/")[-1]
        assert value == expected, f"{wf.meta['id']}: template has {value!r}, registry has {expected!r}"


def test_flux_workflow_uses_registry_files():
    registry = WorkflowRegistry()
    wf = registry.get("image_flux_schnell_q4")
    model = models_registry.MODEL_BY_ID["flux_schnell_q4"]
    expected = {rel.split("/")[-1] for rel in models_registry.model_files(model)}
    referenced = {
        wf.template[node]["inputs"][field]
        for node in wf.template
        for field in ("unet_name", "clip_name", "vae_name")
        if field in wf.template[node].get("inputs", {})
    }
    assert referenced == expected, f"FLUX template references {referenced}, registry expects {expected}"


def test_registry_files_are_folder_prefixed():
    for model in models_registry.MODELS:
        for rel in models_registry.model_files(model):
            folder, sep, name = rel.partition("/")
            assert sep and folder and name, f"{model['id']} has a malformed path: {rel!r}"


def test_notebook_matches_registry_and_templates():
    nb = json.loads(NOTEBOOK.read_text(encoding="utf-8"))
    source = "".join(
        "".join(cell["source"]) for cell in nb["cells"] if cell.get("cell_type") == "code"
    )

    expected = set()
    for model in models_registry.MODELS:
        for rel in models_registry.model_files(model):
            expected.add(rel.split("/")[-1])
    for path in WORKFLOW_DIR.glob("*.json"):
        for node in json.loads(path.read_text(encoding="utf-8")).values():
            if not isinstance(node, dict):
                continue
            inputs = node.get("inputs", {})
            for field in ("ckpt_name", "unet_name", "clip_name", "vae_name", "model_name"):
                value = inputs.get(field)
                if isinstance(value, str) and value:
                    expected.add(value)

    # Each bare filename the notebook saves (not a URL) must be one the registry
    # or a workflow template expects.
    downloaded = set(re.findall(r'"([^"/]+\.(?:safetensors|gguf|ckpt))"', source))
    for filename in downloaded:
        assert filename in expected, f"notebook downloads {filename!r}, which no registry/template expects"

    # The presets must ship the canonical files for the models they advertise.
    for canonical in (
        "v1-5-pruned-emaonly-fp16.safetensors",
        "sd_xl_base_1.0.safetensors",
        "flux1-schnell-Q4_0.gguf",
        "t5-v1_1-xxl-encoder-Q5_K_M.gguf",
        "ae.safetensors",
    ):
        assert canonical in downloaded, f"notebook is missing preset file {canonical!r}"

    for stale in (
        "sd_v1-5_pruned_emaonly_fp16.safetensors",
        "flux1-schnell-Q4_K_S.gguf",
        "ae_schnell.safetensors",
        "t5-v1_1-xxl-encoder-Q5_1.gguf",
    ):
        assert stale not in source, f"notebook still downloads stale name {stale!r}"


def test_notebook_lists_current_presets():
    nb = json.loads(NOTEBOOK.read_text(encoding="utf-8"))
    source = "".join(
        "".join(cell["source"]) for cell in nb["cells"] if cell.get("cell_type") == "code"
    )
    for preset in (
        "SD 1.5 (fastest, any GPU)",
        "Pony Diffusion V6 XL",
        "SDXL (high quality",
        "SDXL + FLUX schnell Q4",
        "Everything incl. Wan 2.1 video",
    ):
        assert preset in source, f"notebook is missing preset {preset!r}"
