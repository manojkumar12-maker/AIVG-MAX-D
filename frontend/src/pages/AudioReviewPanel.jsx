import { useEffect, useRef, useState } from 'react'
import { AlertTriangle, CheckCircle2, Loader2 } from 'lucide-react'
import backendClient, { getToken } from '../services/backendClient'
import { audioReviewFetchKey, lineAudioReview, runningJobLabel } from '../lib/audioReview'

/**
 * Audio Review UI (Phase 5.7): read-and-review surface for generated dialogue
 * audio. Review only — no generation is triggered from here. Failed
 * generation attempts are listed as failures and never presented as playable
 * assets; a take whose file is missing shows an inline message and never
 * touches project state.
 */
export default function AudioReviewPanel({ filmId, disabled, onChanged, refreshSignal = 0 }) {
  const [lines, setLines] = useState(null)
  const [error, setError] = useState(null)
  const [unavailable, setUnavailable] = useState({})
  const [selectError, setSelectError] = useState(null)
  const [reloadKey, setReloadKey] = useState(0)
  const mounted = useRef(true)
  const fetchKey = audioReviewFetchKey(filmId, refreshSignal, reloadKey)

  useEffect(() => {
    mounted.current = true
    return () => { mounted.current = false }
  }, [])

  useEffect(() => {
    let live = true
    setUnavailable({})
    setSelectError(null)
    backendClient.getArtifact(filmId, 'dialogue')
      .then((data) => {
        if (!live) return
        setLines((data.data || data).lines || [])
        setError(null)
      })
      .catch((err) => {
        if (!live) return
        if (err?.status === 404) { setLines([]); setError(null); return }
        setError(err)
      })
    return () => { live = false }
  }, [fetchKey, filmId])

  const select = async (lineId, takeId) => {
    setSelectError(null)
    try {
      await backendClient.selectDialogueTake(filmId, lineId, takeId)
      if (!mounted.current) return
      // Only after the backend confirms: re-read the artifact so the Selected
      // badge moves, never optimistically.
      setReloadKey((n) => n + 1)
      onChanged?.()
    } catch (err) {
      if (!mounted.current) return
      setSelectError(err?.message || 'Selection failed.')
    }
  }

  if (error) {
    return (
      <p role="alert" className="rounded-xl border border-red-500/30 bg-red-500/10 p-3 text-xs text-red-300">
        {error?.message || 'Could not load dialogue audio.'}
      </p>
    )
  }
  if (lines === null) {
    return <Loader2 size={14} className="spin" aria-label="Loading audio review" />
  }
  if (lines.length === 0) {
    return (
      <p className="text-xs text-muted">
        No dialogue lines yet. Approve a screenplay and extract dialogue to review its audio here.
      </p>
    )
  }

  return (
    <div className="space-y-3" data-testid="audio-review">
      {selectError && (
        <p role="alert" className="rounded-xl border border-red-500/30 bg-red-500/10 p-3 text-xs text-red-300">
          {selectError}
        </p>
      )}
      {lines.map((line) => {
        const view = lineAudioReview(line)
        return (
          <div key={line.id} className="rounded-xl border border-border/60 p-3" data-testid={`review-${line.id}`}>
            <p className="text-xs text-secondary">
              {line.speaker_name}{line.scene_number ? ` · scene ${line.scene_number}` : ''}: “{line.text}”
            </p>
            {view.running && (
              <p className="mt-2 flex items-center gap-1 text-xs text-muted">
                <Loader2 size={12} className="spin" aria-hidden /> {runningJobLabel(view.running)}
              </p>
            )}
            {view.failedAttempts.map((f, i) => (
              <p key={f.jobId || `failed-${i}`} className="mt-2 flex items-center gap-1 rounded-lg border border-amber-500/30 bg-amber-500/10 p-2 text-xs text-amber-200">
                <AlertTriangle size={12} aria-hidden /> Generation failed — {f.error}
                {f.jobId ? <span className="text-muted">(job {f.jobId})</span> : null}
              </p>
            ))}
            {view.takes.length === 0 && !view.running && view.failedAttempts.length === 0 && (
              <p className="mt-2 text-xs text-muted">No audio generated for this line yet.</p>
            )}
            <ul className="mt-2 space-y-2" style={{ listStyle: 'none', padding: 0 }}>
              {view.takes.map((take) => (
                <li key={take.id} className="flex flex-col gap-1 sm:flex-row sm:items-center sm:gap-3">
                  {take.playable ? (
                    unavailable[take.filename] ? (
                      <span className="text-xs text-amber-200" role="status">
                        Audio unavailable — the generated file is missing or cannot be served.
                      </span>
                    ) : (
                      <audio
                        controls
                        preload="none"
                        src={backendClient.outputUrl(take.filename, getToken())}
                        onError={() => setUnavailable((u) => ({ ...u, [take.filename]: true }))}
                        className="h-8 max-w-full"
                        aria-label={`Voice take ${take.id} for line ${line.speaker_name || line.id}`}
                      />
                    )
                  ) : (
                    <span className="text-xs text-amber-200" role="status">Take has no audio file.</span>
                  )}
                  <button
                    type="button"
                    disabled={disabled || take.is_selected}
                    onClick={() => select(line.id, take.id)}
                    aria-label={`Select take ${take.id}`}
                    className="inline-flex items-center gap-1 self-start rounded-lg border border-border px-2 py-1 text-xs text-secondary disabled:opacity-50"
                  >
                    {take.is_selected ? <><CheckCircle2 size={12} aria-hidden /> Selected</> : 'Select'}
                  </button>
                  <span className="min-w-0 truncate text-xs text-muted">{take.filename}</span>
                </li>
              ))}
            </ul>
          </div>
        )
      })}
    </div>
  )
}
