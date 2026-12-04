// Pure helpers for the audio review UI (Phase 5.7). Kept framework-free so
// tests/audioReview.test.mjs can exercise them under node --test, like the
// other src/lib modules.

// Job statuses come from the backend's JobManager STATUS_ORDER.
const RUNNING = ['queued', 'loading_model', 'generating', 'processing', 'saving']

/**
 * Review view-model for one dialogue line's generation history: failed
 * attempts stay visible as failures (never as playable assets), a running
 * attempt is reported as in-flight, and completed takes are listed newest
 * first with the currently selected one flagged.
 */
export function lineAudioReview(line) {
  const generations = Array.isArray(line?.generations) ? line.generations : []
  const takes = Array.isArray(line?.takes) ? line.takes : []
  const selectedId = takes.find((t) => t.selected)?.id || null
  const failed = generations
    .filter((g) => (g.status || 'submitted') === 'failed')
    .map((g) => ({ jobId: g.job_id || null, error: g.error || 'Generation failed.' }))
  const running = generations.find((g) => RUNNING.includes(g.status)) || null

  const rows = takes
    .slice()
    .sort((a, b) => String(b.created_at || '').localeCompare(String(a.created_at || '')))
    .map((t) => ({
      ...t,
      is_selected: t.id === selectedId,
      playable: !!t.filename,
    }))
  return {
    takes: rows,
    selectedId,
    failedAttempts: failed,
    running: running ? { jobId: running.job_id || null, status: running.status } : null,
  }
}

/**
 * Text for the in-flight generation row. The contract is `jobId` (never the
 * raw `job_id`); a generation without an identifier still renders a usable
 * sentence instead of "job undefined".
 */
export function runningJobLabel(running) {
  if (!running) return null
  return running.jobId ? `Generation running (job ${running.jobId}).` : 'Generation running.'
}

/**
 * Fetch identity for the review panel. A change in film, parent refresh
 * signal or local reload counter must produce a new key (one re-read of the
 * dialogue artifact); otherwise the key is stable so the panel does not
 * refetch on unrelated re-renders.
 */
export function audioReviewFetchKey(filmId, refreshSignal, reloadKey) {
  return `${filmId || ''}:${refreshSignal || 0}:${reloadKey || 0}`
}

/**
 * One-line summary of a character's saved voice identity, used in the review
 * header. Missing fields render as dashes so nothing is invented.
 */
export function voiceSummary(voice) {
  if (!voice || typeof voice !== 'object') return null
  const parts = [
    ['voice_id', voice.voice_id],
    ['language', voice.language],
    ['accent', voice.accent],
    ['style', voice.style],
  ]
    .filter(([, v]) => v)
    .map(([k, v]) => `${k}: ${v}`)
  return parts.length ? parts.join(' · ') : null
}
