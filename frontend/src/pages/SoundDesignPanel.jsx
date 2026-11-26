import { useEffect, useState } from 'react'
import { CheckCircle2, Loader2, Pencil, Plus, Save, Trash2, Undo2, X } from 'lucide-react'

const CUE_TYPES = ['ambience', 'foley', 'sfx', 'music']

function blankDraft() {
  return {
    type: 'ambience', name: '', scene_id: '', shot_id: '', character_id: '',
    dialogue_line_id: '', start: '', duration_seconds: '', intensity: 5, description: '',
  }
}

function draftFromCue(cue) {
  return {
    type: cue.type || 'ambience',
    name: cue.name || '',
    scene_id: cue.scene_id || '',
    shot_id: cue.shot_id || '',
    character_id: cue.character_id || '',
    dialogue_line_id: cue.dialogue_line_id || '',
    start: cue.start || '',
    duration_seconds: cue.duration_seconds ?? '',
    intensity: cue.intensity ?? 5,
    description: cue.description || '',
  }
}

function toPatch(draft) {
  const patch = {
    type: draft.type,
    name: draft.name,
    scene_id: draft.scene_id,
    shot_id: draft.shot_id,
    character_id: draft.character_id,
    dialogue_line_id: draft.dialogue_line_id,
    start: draft.start,
    intensity: Number(draft.intensity),
    description: draft.description,
    duration_seconds: draft.duration_seconds === '' ? null : Number(draft.duration_seconds),
  }
  if (Number.isNaN(patch.intensity)) patch.intensity = 5
  if (patch.duration_seconds !== null && Number.isNaN(patch.duration_seconds)) patch.duration_seconds = null
  return patch
}

const fieldCls =
  'w-full rounded-md border border-white/10 bg-black/30 px-2 py-1.5 text-sm text-white/90 outline-none focus:border-white/30'

function Select({ label, value, onChange, options, disabled }) {
  return (
    <label className="block">
      <span className="mb-1 block text-xs font-medium text-white/60">{label}</span>
      <select className={fieldCls} value={value} onChange={(e) => onChange(e.target.value)} disabled={disabled}>
        <option value="">—</option>
        {options.map((o) => (
          <option key={o.value} value={o.value}>{o.label}</option>
        ))}
      </select>
    </label>
  )
}

function CueFields({ value, onChange, film, lines, disabled }) {
  const scenes = film?.scenes || []
  const characters = film?.continuity?.characters || []
  const scene = scenes.find((s) => s.id === value.scene_id)
  const shots = scene?.shots || []
  const set = (field, v) => onChange({ ...value, [field]: v })
  return (
    <div className="grid gap-2 sm:grid-cols-2">
      <Select
        label="Type"
        value={value.type}
        disabled={disabled}
        onChange={(v) => set('type', v)}
        options={CUE_TYPES.map((t) => ({ value: t, label: t }))}
      />
      <label className="block">
        <span className="mb-1 block text-xs font-medium text-white/60">Name</span>
        <input
          aria-label="Cue name"
          className={fieldCls}
          value={value.name}
          disabled={disabled}
          onChange={(e) => set('name', e.target.value)}
        />
      </label>
      <Select
        label="Scene"
        value={value.scene_id}
        disabled={disabled}
        onChange={(v) => onChange({ ...value, scene_id: v, shot_id: '' })}
        options={scenes.map((s, i) => ({ value: s.id, label: `${i + 1}. ${s.slugline || s.title || s.id}` }))}
      />
      <Select
        label="Shot"
        value={value.shot_id}
        disabled={disabled || !value.scene_id}
        onChange={(v) => set('shot_id', v)}
        options={shots.map((s, i) => ({ value: s.id, label: s.title || `Shot ${i + 1}` }))}
      />
      <Select
        label="Character"
        value={value.character_id}
        disabled={disabled}
        onChange={(v) => set('character_id', v)}
        options={characters.map((c) => ({ value: c.id, label: c.name }))}
      />
      <Select
        label="Dialogue line"
        value={value.dialogue_line_id}
        disabled={disabled}
        onChange={(v) => set('dialogue_line_id', v)}
        options={lines.map((l) => ({
          value: l.id,
          label: `${l.character_id || 'line'}: ${String(l.text || '').slice(0, 40)}`,
        }))}
      />
      <label className="block">
        <span className="mb-1 block text-xs font-medium text-white/60">Start / context</span>
        <input
          aria-label="Cue start"
          className={fieldCls}
          value={value.start}
          disabled={disabled}
          placeholder="e.g. under line 2"
          onChange={(e) => set('start', e.target.value)}
        />
      </label>
      <label className="block">
        <span className="mb-1 block text-xs font-medium text-white/60">Duration (seconds)</span>
        <input
          aria-label="Cue duration"
          type="number"
          min="0"
          step="0.5"
          className={fieldCls}
          value={value.duration_seconds}
          disabled={disabled}
          onChange={(e) => set('duration_seconds', e.target.value)}
        />
      </label>
      <label className="block">
        <span className="mb-1 block text-xs font-medium text-white/60">Intensity (0–10)</span>
        <input
          aria-label="Cue intensity"
          type="range"
          min="0"
          max="10"
          step="1"
          className="w-full"
          value={value.intensity}
          disabled={disabled}
          onChange={(e) => set('intensity', e.target.value)}
        />
      </label>
      <label className="block sm:col-span-2">
        <span className="mb-1 block text-xs font-medium text-white/60">Description</span>
        <textarea
          aria-label="Cue description"
          rows={2}
          className={fieldCls}
          value={value.description}
          disabled={disabled}
          onChange={(e) => set('description', e.target.value)}
        />
      </label>
    </div>
  )
}

export default function SoundDesignPanel({ filmId, api, disabled = false, onChanged }) {
  const [plan, setPlan] = useState(null)
  const [film, setFilm] = useState(null)
  const [lines, setLines] = useState([])
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(false)
  const [adding, setAdding] = useState(null)
  const [editing, setEditing] = useState(null)

  useEffect(() => {
    let live = true
    setError(null)
    Promise.all([api.getSoundPlan(filmId), api.getFilm(filmId)])
      .then(([p, f]) => {
        if (!live) return
        setPlan(p)
        setFilm(f)
      })
      .catch((err) => { if (live) setError(err) })
    api.getArtifact(filmId, 'dialogue')
      .then((d) => { if (live) setLines(d?.data?.lines || []) })
      .catch(() => { if (live) setLines([]) })
    return () => { live = false }
  }, [filmId, api])

  const run = (fn) => async () => {
    setBusy(true)
    setError(null)
    try {
      await fn()
      setPlan(await api.getSoundPlan(filmId))
      if (onChanged) onChanged()
    } catch (err) {
      setError(err)
    } finally {
      setBusy(false)
    }
  }

  if (error && !plan) {
    return (
      <p role="alert" className="rounded-xl border border-red-500/30 bg-red-500/10 p-3 text-xs text-red-300">
        {error.message || 'Could not load the sound plan.'}
      </p>
    )
  }
  if (!plan) {
    return (
      <p className="flex items-center gap-2 text-xs text-muted">
        <Loader2 size={12} className="animate-spin" /> Loading sound plan…
      </p>
    )
  }

  const approved = plan.status === 'approved'
  const locked = approved || disabled
  const report = plan.report || { ok: true, errors: [], warnings: [] }
  const problems = error?.problems || []
  const warningCount = report.warnings?.length || 0

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2 text-xs text-muted">
        <span data-testid="sound-plan-status">
          {approved ? 'Approved' : plan.version ? 'Draft' : 'Not started'}
        </span>
        {plan.version && <span className="rounded-md bg-white/5 px-2 py-0.5">v{plan.version}</span>}
        <span>{plan.cues.length} cue{plan.cues.length === 1 ? '' : 's'}</span>
        {plan.versions?.length > 1 && (
          <span data-testid="sound-plan-versions" title="Version history">
            {plan.versions.map((v) => `v${v.version}${v.status === 'approved' ? ' ✓' : ''}`).join(' · ')}
          </span>
        )}
        {warningCount > 0 && <span className="text-yellow-300">{warningCount} warning{warningCount === 1 ? '' : 's'}</span>}
        {!approved && (
          <button
            type="button"
            disabled={locked || !report.ok}
            onClick={run(() => api.approveArtifact(filmId, 'sound_plan'))}
            className="ml-auto inline-flex items-center gap-1 rounded-lg bg-green-500/20 px-3 py-1.5 text-xs text-green-300 disabled:opacity-40"
          >
            <CheckCircle2 size={12} /> Approve
          </button>
        )}
        {approved && (
          <button
            type="button"
            disabled={disabled}
            onClick={run(() => api.unapproveArtifact(filmId, 'sound_plan'))}
            className="ml-auto inline-flex items-center gap-1 rounded-lg bg-yellow-500 px-3 py-1.5 text-xs font-semibold text-black disabled:opacity-40"
          >
            <Undo2 size={12} /> Unapprove
          </button>
        )}
      </div>

      {error && (
        <div role="alert" className="rounded-xl border border-red-500/30 bg-red-500/10 p-3 text-xs text-red-300">
          <p>{error.message || 'The change was rejected.'}</p>
          {problems.length > 0 && (
            <ul className="mt-1 list-disc pl-4">
              {problems.map((p, i) => <li key={i}>{p.message}</li>)}
            </ul>
          )}
        </div>
      )}

      {plan.cues.length === 0 && !adding && (
        <p className="text-xs text-muted">No cues planned yet. Add ambience, foley, SFX or music per scene.</p>
      )}

      <ul className="space-y-2">
        {plan.cues.map((cue) => (
          <li key={cue.id} className="rounded-xl border border-white/10 bg-white/5 p-3">
            {editing?.id === cue.id ? (
              <div className="space-y-2">
                <CueFields
                  value={editing.draft}
                  onChange={(draft) => setEditing({ id: cue.id, draft })}
                  film={film}
                  lines={lines}
                  disabled={busy}
                />
                <div className="flex gap-2">
                  <button
                    type="button"
                    disabled={busy}
                    onClick={run(async () => {
                      await api.updateSoundCue(filmId, cue.id, toPatch(editing.draft))
                      setEditing(null)
                    })}
                    className="inline-flex items-center gap-1 rounded-lg bg-primary/20 px-3 py-1.5 text-xs text-primary disabled:opacity-40"
                  >
                    {busy ? <Loader2 size={12} className="animate-spin" /> : <Save size={12} />} Save
                  </button>
                  <button
                    type="button"
                    onClick={() => setEditing(null)}
                    className="inline-flex items-center gap-1 rounded-lg border border-border px-3 py-1.5 text-xs text-secondary"
                  >
                    <X size={12} /> Cancel
                  </button>
                </div>
              </div>
            ) : (
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div className="min-w-0">
                  <p className="text-sm font-medium">
                    <span className="mr-2 rounded bg-white/10 px-1.5 py-0.5 text-[10px] uppercase tracking-wide text-muted">{cue.type}</span>
                    {cue.name}
                  </p>
                  <p className="mt-1 text-xs text-muted">
                    {[
                      cue.scene_id && `scene ${cue.scene_id}`,
                      cue.shot_id && `shot ${cue.shot_id}`,
                      cue.start && `start: ${cue.start}`,
                      cue.duration_seconds ? `${cue.duration_seconds}s` : '',
                      `intensity ${cue.intensity}`,
                    ].filter(Boolean).join(' · ')}
                  </p>
                  {cue.description && <p className="mt-1 text-xs text-secondary">{cue.description}</p>}
                </div>
                <div className="flex shrink-0 gap-1">
                  <button
                    type="button"
                    aria-label={`Edit ${cue.name}`}
                    disabled={locked}
                    onClick={() => { setAdding(null); setEditing({ id: cue.id, draft: draftFromCue(cue) }) }}
                    className="rounded-md border border-border p-1.5 text-xs text-secondary disabled:opacity-40"
                  >
                    <Pencil size={12} />
                  </button>
                  <button
                    type="button"
                    aria-label={`Delete ${cue.name}`}
                    disabled={locked}
                    onClick={run(() => api.deleteSoundCue(filmId, cue.id))}
                    className="rounded-md border border-border p-1.5 text-xs text-secondary disabled:opacity-40"
                  >
                    <Trash2 size={12} />
                  </button>
                </div>
              </div>
            )}
          </li>
        ))}
      </ul>

      {adding ? (
        <section className="rounded-xl border border-white/10 bg-white/5 p-3">
          <CueFields
            value={adding}
            onChange={setAdding}
            film={film}
            lines={lines}
            disabled={busy}
          />
          <div className="mt-2 flex gap-2">
            <button
              type="button"
              disabled={busy || !adding.name.trim()}
              onClick={run(async () => {
                await api.addSoundCue(filmId, toPatch(adding))
                setAdding(null)
              })}
              className="inline-flex items-center gap-1 rounded-lg bg-primary/20 px-3 py-1.5 text-xs text-primary disabled:opacity-40"
            >
              {busy ? <Loader2 size={12} className="animate-spin" /> : <Plus size={12} />} Add cue
            </button>
            <button
              type="button"
              onClick={() => setAdding(null)}
              className="inline-flex items-center gap-1 rounded-lg border border-border px-3 py-1.5 text-xs text-secondary"
            >
              <X size={12} /> Cancel
            </button>
          </div>
        </section>
      ) : (
        <button
          type="button"
          disabled={locked}
          onClick={() => { setEditing(null); setAdding(blankDraft()) }}
          className="inline-flex items-center gap-1 rounded-lg bg-primary/20 px-3 py-1.5 text-xs text-primary disabled:opacity-40"
        >
          <Plus size={12} /> Add cue
        </button>
      )}

      {report.errors?.length > 0 && (
        <div role="status" className="rounded-xl border border-red-500/30 bg-red-500/10 p-3 text-xs text-red-300">
          <p className="font-medium">Validation problems</p>
          <ul className="mt-1 list-disc pl-4">
            {report.errors.map((p, i) => <li key={i}>{p.message}</li>)}
          </ul>
        </div>
      )}
      {approved && (
        <p className="text-xs text-muted">Approved plans are locked: unapprove to edit cues.</p>
      )}
    </div>
  )
}
