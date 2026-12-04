# Adapter API

The adapter is the only public surface in front of ComfyUI. Base URL is your tunnel URL
(`https://<name>.trycloudflare.com`) or `http://127.0.0.1:8189` locally.

## Authentication

- Every `/api/*` route and `/ws/jobs` requires the session token.
- `/health` is public.
- Send the token as `X-Session-Token: <token>` or as a `?token=<token>` query parameter. The query
  form exists so `<img>` and `<video>` tags can load outputs; prefer the header everywhere else.
- A missing or wrong token returns `401` with `{"error": {"code": "invalid_token", ...}}`.
- Every authenticated request consumes the token's rate-limit budget (30 requests per 60 seconds).
  The budget is shared across all authenticated endpoints, including polling.

## Common response shapes

Errors raised by the adapter use:

```json
{
  "error": {
    "code": "insufficient_vram",
    "message": "Workflow 'video_wan_i2v' needs about 22GB of VRAM; this GPU reports 15.0GB.",
    "hint": "Pick a smaller workflow or reduce resolution and frame count."
  }
}
```

Generation jobs report their own errors on the job object (`status: "failed"`, `error`,
`error_hint`).

## Health and status

### `GET /health` (public)

Liveness and capability summary. Also reports whether ComfyUI and Drive are available.

```json
{
  "backend_online": true,
  "comfyui_online": true,
  "drive_available": false,
  "gpu_name": "Tesla T4",
  "gpu_vram_gb": 15.0,
  "loaded_models": [],
  "queue_size": 0,
  "active_jobs": 0,
  "capabilities": {
    "image": true,
    "video": true,
    "image_to_image": true,
    "image_to_video": true,
    "max_concurrent_jobs": 1,
    "vram_class": "MEDIUM_VRAM"
  },
  "backend_version": "1.0.0"
}
```

`queue_size` is the number of jobs currently in the internal queue; `active_jobs` counts jobs in
`loading_model`, `generating`, `processing` or `saving`.

### `GET /api/status`

Authenticated variant with queue counts, persisted settings and uptime:

```json
{
  "backend_online": true,
  "comfyui_online": true,
  "drive_available": false,
  "gpu_name": "Tesla T4",
  "gpu_vram_gb": 15.0,
  "queue": {"queued": 0, "generating": 0, "completed": 4, "failed": 0},
  "settings": {"save_to_drive": false, "low_vram": false, "unload_after_job": false},
  "uptime_seconds": 123.4
}
```

### `GET /api/capabilities`

Returns the `capabilities` object from `/health`.

## Models and workflows

### `GET /api/models`

Returns registry entries with install status:

```json
{
  "models": [
    {
      "id": "sdxl",
      "name": "Stable Diffusion XL 1.0 base",
      "type": "image",
      "file": "checkpoints/sd_xl_base_1.0.safetensors",
      "url": "https://huggingface.co/...",
      "vram_gb": 12,
      "disk_gb": 7,
      "license": "CreativeML Open RAIL++-M ...",
      "license_url": "https://huggingface.co/...",
      "recommended_for": ["MEDIUM_VRAM", "HIGH_VRAM"],
      "installed": true
    }
  ]
}
```

### `GET /api/workflows`

Returns every template's public metadata (the internal `param_map` is omitted). `experimental`
marks templates that need extra nodes or are not production-ready.

## Uploads

### `POST /api/upload`

Multipart form upload with a single `file` field.

- 25 MB cap (`OGAI_MAX_UPLOAD_BYTES`).
- Content is sniffed by magic bytes, not the declared MIME type.
- Accepted: PNG, JPEG, WebP, GIF.
- Filenames are sanitised and prefixed with a timestamp.

```json
{"url": "1700000000_reference.png", "filename": "1700000000_reference.png", "size_bytes": 12345, "mime": "image/png"}
```

Pass the returned filename as `image` in an image-to-image or image-to-video request.

## Generation

All `/api/generate/*` routes accept JSON and return
`{"job_id": "...", "status": "queued", "workflow_id": "..."}`. The job then runs asynchronously;
poll `GET /api/jobs/{job_id}` or subscribe to `/ws/jobs`. TTS is not one of these routes; see
[Dialogue line text-to-speech](#dialogue-line-text-to-speech-local-voice-takes).

| Endpoint | Kind | Workflow type + mode |
|---|---|---|
| `POST /api/generate/image` | text-to-image | `image` + `text-to-image` |
| `POST /api/generate/image-to-image` | image-to-image | `image` + `image-to-image` |
| `POST /api/generate/video` | text-to-video | `video` + `text-to-video` |
| `POST /api/generate/image-to-video` | image-to-video | `video` + `image-to-video` |

Text-to-speech is not served by a `/api/generate/*` route: a voice take always belongs to a
dialogue line of a film project, so TTS is submitted through
`POST /api/films/{project_id}/dialogue/lines/{line_id}/generate` (see
[Dialogue line text-to-speech](#dialogue-line-text-to-speech-local-voice-takes)).

### Request body

| Field | Type | Notes |
|---|---|---|
| `prompt` | string | Required. |
| `negative_prompt` | string | Used by templates that map it (SD 1.5, SDXL, video). |
| `model` | string | Registry id (`sd15`, `sdxl`, `flux_schnell_q4`, `wan21_t2v_480p`, `wan21_i2v_480p`, `ltxvideo_2b`, `animatediff_motion_v15`, `chatterbox_tts`). Must be installed; must match the workflow's `requires_model`. |
| `workflow_id` | string | Explicit template id. Must match the endpoint's type and mode. `model` alone does not select a template; the studio picks one by model id and sends this. Without it the adapter falls back to the first non-experimental template for the mode. |
| `width`, `height` | integer | Multiples of 8, at least 64, within the template's maximum. Defaults come from the template. |
| `steps`, `cfg`, `seed`, `sampler`, `scheduler` | number/string | Mapped where the template supports them. |
| `batch_size` | integer | 1-4, image workflows only. |
| `frames`, `fps` | integer | Video workflows. `frames` must be 8 to the template's `max_frames` (default max 121). |
| `strength` | number | Image-to-image denoise strength. |
| `image` | string | Uploaded filename for image-to-image or image-to-video. Required by those modes. |

The UI may send additional fields (for example `motion_strength`); they are ignored unless the
workflow's `param_map` maps them.

### Validation before the GPU runs

- `prompt` is required (and `image` for upload-based modes).
- Dimensions must be multiples of 8 and within the template's limits.
- `frames` and `batch_size` must be in range.
- The model must be installed and must be the one the template requires.
- The detected GPU VRAM must meet the template's `min_vram_gb`.
- Every node class referenced by the template must exist in ComfyUI.

Failures return `400` (`missing_model`, `missing_dependency`, `insufficient_vram`) or `422`
(validation), before a job is created.

### Example

```bash
curl -X POST "$BASE/api/generate/image" \
  -H "X-Session-Token: $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"prompt":"a red fox in snow","model":"sdxl","workflow_id":"image_sdxl_t2i","width":1024,"height":1024,"steps":30}'
```

Send `workflow_id` whenever you request a non-default model: the fallback picks the first
non-experimental template for the mode (for text-to-image that is SD 1.5), and a model that does
not match the template's `requires_model` is rejected with `422`. The studio always sends it.

If the model or nodes are not installed, the same request returns `400` with
`{"error":{"code":"missing_model"|"missing_dependency", "message":…, "hint":…}}`; the `hint`
names the notebook preset that installs it.

### Dialogue line text-to-speech (local voice takes)

TTS is not a generic `/api/generate/*` endpoint. A voice take is generated for one existing
dialogue line of a film project, so the spoken text always comes from the line, never from the
request.

#### `POST /api/films/{project_id}/dialogue/lines/{line_id}/generate`

Submits a local Chatterbox TTS job for one dialogue line through the same GPU queue as image and
video jobs (`backend/adapter/main.py:788`). The endpoint only queues work: a `200` means the job
was accepted, not that audio exists yet.

**Authentication** — `X-Session-Token: <session token>` header (the `?token=<token>` query form is
also accepted). Same session token as every other route, no other credentials. The token is never
accepted in the body.

**Path parameters**

| Parameter | Type | Notes |
|---|---|---|
| `project_id` | string | Film project id, for example `0000-aa-audio-review-5-7`. |
| `line_id` | string | Dialogue line id on the project's active dialogue artifact, for example `l1`. |

**Request body** — optional JSON object. Only fields the `audio_chatterbox_tts` template maps are
used; anything else is stored with the generation record and otherwise ignored.

| Field | Type | Required | Default | Notes |
|---|---|---|---|---|
| `workflow_id` | string | no | the template matching `audio` + `text-to-speech` (`audio_chatterbox_tts` is the only one) | An unknown id returns `404` `missing_workflow`; a template of another type or mode returns `422`. |
| `model` | string | no | the template's `requires_model`, `chatterbox_tts` | An unknown id returns `422`; any other id is rejected as not installed (`400`) or not runnable by this template (`422`). |
| `seed` | integer | no | `0` | Passed to the node unchanged; `0` lets ComfyUI pick a seed. |
| `temperature` | number | no | `0.8` | Chatterbox expressiveness; passed through without bounds checking. |
| `prompt`, `text` | string | ignored | the dialogue line's text | Always overwritten with the line text before rendering, so the request cannot change what is spoken. |

`exaggeration` and `cfg_weight` are fixed at `0.5` in the template and cannot be set through the
API. There are no provider keys and no voice-cloning options: the take uses the Chatterbox default
speaker. The adapter's `save_to_drive` setting is copied into the job params, not read from the
body.

**Response** — `200` returns the queued job plus the generation record appended to the line:

```json
{
  "job_id": "j_7f3a91c2",
  "status": "queued",
  "workflow_id": "audio_chatterbox_tts",
  "generation": {
    "job_id": "j_7f3a91c2",
    "status": "submitted",
    "params": {"prompt": "We leave at dawn.", "text": "We leave at dawn.", "seed": 7,
               "temperature": 0.8, "save_to_drive": false},
    "output": null,
    "error": null,
    "created_at": 1764829200.123
  }
}
```

Three states follow, and only the last produces audio:

1. **Accepted** — the response above; the job is `queued` (later `loading_model`, `generating`, …).
   Poll `GET /api/jobs/{job_id}` or subscribe to `GET /ws/jobs`.
2. **Completed** — the job reaches `completed` and `outputs[0]` describes a file the adapter has
   copied into its own output directory, for example
   `{"filename": "j_7f3a91c2_tts_00007_.flac", "type": "audio", "size_bytes": 184320}`. The name is
   `<job_id>_<ComfyUI filename>` and the extension is whatever the `SaveAudio` node wrote; the
   adapter accepts `.wav`, `.mp3`, `.flac`, `.ogg` and `.m4a`. Nothing is on the line yet.
3. **Persisted take** — call `POST /api/films/{project_id}/dialogue/lines/{line_id}/generations/{job_id}/attach`
   (idempotent). It copies the outcome onto the generation record: a completed job appends a take,
   a failed job records `error` and never creates one.

```json
{
  "generation": {
    "job_id": "j_7f3a91c2",
    "status": "completed",
    "output": {"filename": "j_7f3a91c2_tts_00007_.flac", "url": null},
    "error": null
  }
}
```

`url` is `null`: the adapter stores outputs locally instead of publishing a URL. Playback fetches
`GET /api/output/{filename}` with the same session token (`404` for an unknown file, `422` for an
unsafe name).

`GET /api/films/{project_id}/dialogue/lines/{line_id}/takes` returns `{"generations": […],
"takes": […]}` in append order (the studio sorts them newest first). A take is `{"id": "9c1f0ab2",
"job_id": "j_7f3a91c2", "filename": "j_7f3a91c2_tts_00007_.flac", "selected": false, "created_at":
1764829230.9}`. A new take never changes the selection — selection is explicit through
`POST /api/films/{project_id}/dialogue/lines/{line_id}/takes/{take_id}/select`, which clears any
previous selection on that line. Attaching also works on an approved artifact (it records the
outcome of a job already submitted), but generating new work does not.

**Errors** — the common envelope `{"error":{"code":…,"message":…,"hint":…}}` (see
[Common response shapes](#common-response-shapes)):

| Status | `code` | When |
|---|---|---|
| `401` | `invalid_token` | `Missing session token.` or `Invalid session token.` |
| `429` | `rate_limited` | Too many requests with this token. |
| `404` | `not_found` | `Film project not found.` |
| `404` | `not_found` | `Dialogue line not found.` (no such `line_id` on the dialogue artifact). |
| `404` | `missing_workflow` | An explicit `workflow_id` that does not exist. |
| `404` | `no_audio_workflow` | No template with `_meta.type` `audio` and mode `text-to-speech` is registered in `backend/workflows`; the `hint` explains how to add one. |
| `409` | (see note) | `Dialogue artifact is approved.` — approved dialogue is locked; unapprove it before generating. |
| `400` | `missing_model` | The `chatterbox_tts` file is not visible in ComfyUI's model listing. `hint` names the expected file and the notebook preset. Because that listing is read live, a stopped ComfyUI also lands here. |
| `400` | `missing_dependency` | `FL_ChatterboxTTS` or `SaveAudio` is missing from the ComfyUI node catalog; `hint` names the missing classes and the custom-node install. Requires a reachable ComfyUI to detect. |
| `400` | `insufficient_vram` | ComfyUI reports a GPU smaller than the template's `min_vram_gb` (`8`); the check is skipped when no VRAM figure is available. |
| `422` | `validation` | Body is not a JSON object, an unknown `model` id, a `model` the template cannot run, or a `workflow_id` whose type/mode does not match. |
| `500` | — | ComfyUI stopped answering between validation and graph submission (unhandled `ComfyUIError`, plain `{"detail":"Internal Server Error"}`). Retry once ComfyUI is healthy. |

A `409` here is raised as a plain string detail, so the shared handler reports it under the generic
`queue_full` code and the real reason is in `message`; read `message`, not `code`. Job failures
after acceptance never change the HTTP result of this call — they appear as `status: "failed"` plus
`error` on the job and the generation record.

**Example**

```bash
# PROJECT_ID and LINE_ID come from GET /api/films/{project_id}/dialogue ($PROJECT_ID)
curl -X POST "$BASE/api/films/$PROJECT_ID/dialogue/lines/$LINE_ID/generate" \
  -H "X-Session-Token: $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"seed":7,"temperature":0.8}'
```

## Jobs

The adapter runs one GPU job at a time by default (`OGAI_MAX_CONCURRENT_JOBS=1`). Job state is
persisted to `OGAI_STATE_DIR/jobs.json`; in-flight jobs are marked failed if the adapter restarts.

Job statuses: `queued`, `loading_model`, `generating`, `processing`, `saving`, `completed`,
`failed`, `cancelled`.

### `GET /api/jobs`

Returns `{"jobs": [...]}` sorted by creation time. Optional `?since=<unix timestamp>` returns only
jobs created after that time.

### `GET /api/jobs/{job_id}`

Returns one job:

```json
{
  "job_id": "a1b2c3d4e5f6",
  "type": "image",
  "status": "completed",
  "stage": "completed",
  "progress": null,
  "outputs": [{"filename": "a1b2c3d4e5f6_img_00001_.png", "type": "image", "size_bytes": 123456}],
  "error": null,
  "error_hint": null,
  "params": {"prompt": "...", "model": "sdxl"},
  "created_at": 1700000000.0,
  "started_at": 1700000000.1,
  "finished_at": 1700000012.0
}
```

### `POST /api/jobs/{job_id}/cancel`

Cancels a queued job immediately. For an active job it sets a cancellation flag; the adapter stops
waiting, marks the job `cancelled`, and returns immediately. The ComfyUI prompt may keep running on
the GPU until it finishes; use `POST /api/unload` or restart cell E if you need the GPU back.

### `DELETE /api/jobs/{job_id}`

Cancels (if needed) and removes the job from history. Returns `{"deleted": "<job_id>"}`.

## Results

### `GET /api/output/{filename}`

Downloads a generated file. Requires the token (header or `?token=`). The filename is sanitised and
resolved inside `OGAI_OUTPUT_DIR`; path traversal is rejected.

### `POST /api/unload`

Asks ComfyUI to unload models and free VRAM. Returns `{"unloaded": true}`, or `502` if ComfyUI is
unreachable.

## Settings

### `GET /api/settings`

```json
{"save_to_drive": false, "low_vram": false, "unload_after_job": false, "drive_available": false}
```

### `POST /api/settings`

Accepts any subset of the three booleans and returns the stored settings:

```json
{"save_to_drive": true, "low_vram": false, "unload_after_job": false}
```

| Setting | Effect |
|---|---|
| `save_to_drive` | Mirrors outputs and a metadata sidecar to `OGAI_DRIVE_DIR` when configured. |
| `low_vram` | Rewrites the rendered graph: batch size 1 and latent width/height halved (minimum 320). |
| `unload_after_job` | Calls ComfyUI `/free` after each successful job. |

## WebSocket progress

### `GET /ws/jobs` (WebSocket)

Connect with `wss://<host>/ws/jobs?token=<token>` (or an `x-session-token` header). The server
accepts the socket and pushes:

```json
{"event": "job_update", "job": {"job_id": "...", "status": "generating", "...": "..."}}
```

Clients only need to keep the socket open; inbound messages are ignored. An invalid token closes
the socket with code `4401`. The frontend uses this stream for live updates and still polls
`GET /api/jobs` as a fallback.

## Error status codes

| Status | Meaning |
|---|---|
| `400` | `missing_model`, `missing_dependency` or `insufficient_vram`; the workflow cannot run as requested. |
| `401` | Missing or invalid session token. |
| `404` | Unknown job, output, workflow or mode. |
| `413` | Upload exceeds the size cap. |
| `422` | Validation failure, bad filename, unsupported upload type, or workflow/mode mismatch. |
| `429` | Token rate limit exceeded (30 authenticated requests per 60 seconds). |
| `502` | ComfyUI is unreachable (for example `POST /api/unload`). |
| `500` | Unexpected adapter error. Generation failures are normally reported on the job instead. |

## Quick curl checks

```bash
curl "$BASE/health"
curl -H "X-Session-Token: $TOKEN" "$BASE/api/models"
curl -H "X-Session-Token: $TOKEN" "$BASE/api/jobs"
```
