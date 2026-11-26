# Phase 5.4 — Local TTS: audit findings and integration design

Date: 2026-11-26. Basis: direct code reads this turn, HEAD `514d505`.

## What already exists (reused, not rebuilt)

- **JobManager** (`jobs.py`): single-concurrency FIFO GPU queue, status
  lifecycle, cancel, persistence with restart-recovery, WebSocket fan-out.
  The worker pops `params["_graph"]` and submits via `comfy.submit` — TTS
  rides this unchanged.
- **Workflow registry** (`workflows.py`): type-generic
  (`for_type`/`validate`/`render`); new `backend/workflows/audio_*.json` with
  `_meta.type: "audio"` drops in with no code change.
- **Generate flow** (`main.py:223` `_handle_generate`): picks workflow by
  `GENERATE_ROUTES[kind]`, VRAM guard, node validation, submits job. A TTS
  route is one new dict entry.
- **Output persistence** (`jobs.py:245-270`): scans ComfyUI history for
  `("images","gifs","videos")` — the one genuinely missing piece. Minimal
  extension: add `"audios"` key to `_collect_outputs` and an audio branch in
  `_persist_outputs` type detection (`.wav/.mp3/.flac/.ogg` → `"audio"`).
  `/api/output/` already serves WAV with correct MIME via `mimetypes`.
- **Take history pattern** (`films.py:235,326`): append-only generations,
  idempotent attach by `job_id`, explicit select, failures never delete.
  Dialogue takes copy this exact shape onto dialogue lines.
- **Phase 5.3 dialogue lines** with stable ids and approve gate.

## TTS backend decision

Local-only per repo policy. ComfyUI-native audio workflows exist but the
audio graph ecosystem is far less standardized than image/video; inventing a
fake audio workflow template would violate the no-fabrication rule. The
honest implementation: register an `audio` type in `models_registry`, add the
`"audio"` output-key extension, the takes store, and the API — the actual
`audio_*.json` workflow template is a data file the user drops in for their
ComfyUI audio node set; generation endpoints return a clear 404
("no audio workflow registered") until one exists. No fake success paths.

## Deliberate non-goals

No second queue, no separate JobManager, no parallel scheduler, no cloud TTS
API, no voice cloning uploads, no invented progress percentages.

## Implementation verification (this turn)

- Backend: 100 passed (93 before + 7 TTS tests). One interim failure during
  development was self-inflicted (`_output_kind` referenced before its
  definition in jobs.py) — fixed and the previously green baseline restored
  before continuing.
- `npm test`: pass 45 / fail 0; `npm run build`: clean (`✓ built in 2.44s`).
- Endpoints: POST/GET `/api/films/{id}/dialogue/lines/{lid}/takes`,
  POST `.../generate` (404 with actionable hint until an audio workflow is
  registered — no fake success), POST `.../generations/{job}/attach`
  (TTS-only, idempotent), POST `.../takes/{tid}/select`.
- Store guarantees verified by tests: failed jobs never create takes; takes
  are never auto-selected; regeneration never moves the selection; approved
  artifacts block new generation but still record an in-flight job's outcome.
- Not verified: real GPU audio render (no audio workflow/GPU here by design);
  browser click-through at 390px/1280px deferred to the commit-readiness pass.

## Phase 5.4.1 — readiness, UI QA and final review

Method: read-only audit of the diff plus a scripted browser pass against the
running adapter (auth enforced, isolated film copy under /tmp so the committed
QA projects were untouched), at 1280px and 390px, driving Connect → Creative
Studio → Generate voice and reading the surfaced error text.

Findings and fixes:

1. Missing-workflow 404 returned a flat body (`{"error": "<code>", ...}`), so
   the client's `friendlyError` read nothing and the UI showed only
   "Request failed with status 404". `backend/adapter/main.py` now raises the
   documented envelope `{"error": {"code", "message", "hint"}}`, matching the
   ComfyUI error path.
2. Take playback read `localStorage['session_token']`, a key nothing writes
   (the client stores `ogai.sessionToken` in sessionStorage), so audio URLs
   were tokenless and would 401. Now `backendClient.outputUrl(file, getToken())`.
3. The panel error used `className="error-text"`, defined in no stylesheet, so
   it rendered unstyled and overlapped the next block at 390px. Now the app's
   standard alert styling, and the hint is shown alongside the message.

Re-verified: 1280px and 390px both render the dialogue panel, surface the
actionable hint, report no page or console errors, no horizontal overflow,
no clipped text and no overlaps. `python -m pytest backend/tests -q` → 100
passed; `npm test` → 45 pass / 0 fail; `npm run build` → clean.

Limitations: no audio workflow template exists (documented 404 by design), so
no real TTS render and no playback of an existing take were exercised; the
"no overlaps" result covers the states reachable without one.
