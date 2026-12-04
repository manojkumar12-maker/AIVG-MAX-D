import { useEffect, useRef, useState } from 'react'
import { AudioLines, Loader2, Play, Check } from 'lucide-react'
import backendClient, { getToken } from '../services/backendClient'

/**
 * TTS area for one dialogue line (Phase 5.4). Submits through the existing
 * JobManager queue, polls the job, attaches the finished output and lets the
 * user pick which take is the line's preferred audio. Hidden until an audio
 * workflow is registered on the backend — no fake UI, no fake progress.
 */
export default function DialogueTakesPanel({ filmId, line, onChanged, onAudioChanged, disabled }) {
  const [takes, setTakes] = useState([])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const [playingId, setPlayingId] = useState(null)
  const audioRef = useRef(null)

  const activeGeneration = (line.generations || []).find((g) => g.status === 'submitted')
  const selectedId = (line.takes || []).find((t) => t.selected)?.id || null

  // Latest callbacks, so the poll effect depends only on the job it polls.
  // Listing them as deps restarts the poll on every parent render, and the
  // cleanup marks the in-flight tick cancelled before its attach POST is sent.
  const notifyRef = useRef({ onChanged, onAudioChanged })
  notifyRef.current = { onChanged, onAudioChanged }

  useEffect(() => {
    let live = true
    backendClient.dialogueLineTakes(filmId, line.id)
      .then((data) => { if (live) setTakes(data.takes || []) })
      .catch(() => { if (live) setTakes([]) })
    return () => { live = false }
  }, [filmId, line.id])

  // Poll a running job and attach its outcome when done.
  useEffect(() => {
    if (!activeGeneration) return
    let cancelled = false
    const tick = async () => {
      try {
        const job = await backendClient.getJob(activeGeneration.job_id)
        if (cancelled) return
        if (['completed', 'failed', 'cancelled'].includes(job.status)) {
          await backendClient.attachDialogueTtsJob(filmId, line.id, activeGeneration.job_id)
          notifyRef.current.onAudioChanged?.()
          notifyRef.current.onChanged?.()
          return
        }
      } catch {
        // backend blip — keep polling until unmounted
      }
      if (!cancelled) timer = setTimeout(tick, 2500)
    }
    let timer = setTimeout(tick, 2500)
    return () => { cancelled = true; clearTimeout(timer) }
  }, [activeGeneration?.job_id, filmId, line.id])

  const generate = async () => {
    setBusy(true)
    setError(null)
    try {
      const result = await backendClient.generateDialogueTts(filmId, line.id, {})
      onChanged?.()
      const job = await backendClient.getJob(result.job_id)
      if (['completed', 'failed', 'cancelled'].includes(job.status)) {
        await backendClient.attachDialogueTtsJob(filmId, line.id, result.job_id)
        onAudioChanged?.()
        onChanged?.()
      }
    } catch (err) {
      setError(err?.hint ? `${err.message} ${err.hint}` : err?.message || 'TTS submission failed.')
    } finally {
      setBusy(false)
    }
  }

  const play = (take) => {
    if (audioRef.current) { audioRef.current.pause() }
    const url = backendClient.outputUrl(take.filename, getToken())
    const audio = new Audio(url)
    audioRef.current = audio
    setPlayingId(take.id)
    audio.onended = () => setPlayingId(null)
    audio.play().catch(() => setPlayingId(null))
  }

  const select = async (takeId) => {
    try {
      await backendClient.selectDialogueTake(filmId, line.id, takeId)
      onAudioChanged?.()
      onChanged?.()
    } catch (err) {
      setError(err?.message || 'Selection failed.')
    }
  }

  return (
    <div className="dialogue-takes" data-testid={`takes-${line.id}`}>
      <div className="row" style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
        <AudioLines size={14} aria-hidden />
        <button
          type="button"
          onClick={generate}
          disabled={disabled || busy || activeGeneration}
          aria-label={`Generate voice for line ${line.speaker_name || line.id}`}
        >
          {busy || activeGeneration ? <Loader2 size={14} className="spin" aria-hidden /> : <AudioLines size={14} aria-hidden />}
          {busy || activeGeneration ? 'Generating…' : 'Generate voice'}
        </button>
        {(line.takes || []).length > 0 && <span className="muted">{(line.takes || []).length} take(s)</span>}
      </div>
      {error && (
        <p role="alert" className="mt-2 rounded-xl border border-red-500/30 bg-red-500/10 p-3 text-xs text-red-300">
          {error}
        </p>
      )}
      <ul style={{ listStyle: 'none', padding: 0, margin: '6px 0 0' }}>
        {(line.takes || []).map((take) => (
          <li key={take.id} style={{ display: 'flex', gap: 8, alignItems: 'center', padding: '2px 0' }}>
            <button type="button" onClick={() => play(take)} aria-label={`Play take ${take.id}`}>
              <Play size={12} aria-hidden /> {playingId === take.id ? 'Playing' : 'Play'}
            </button>
            <button
              type="button"
              onClick={() => select(take.id)}
              disabled={take.selected}
              aria-label={`Select take ${take.id}`}
            >
              {take.selected || take.id === selectedId ? <><Check size={12} aria-hidden /> Selected</> : 'Select'}
            </button>
            <span className="muted">{take.filename}</span>
          </li>
        ))}
      </ul>
    </div>
  )
}
