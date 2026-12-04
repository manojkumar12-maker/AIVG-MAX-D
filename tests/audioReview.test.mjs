import test from 'node:test'
import assert from 'node:assert/strict'

import { audioReviewFetchKey, lineAudioReview, runningJobLabel, voiceSummary } from '../frontend/src/lib/audioReview.js'

test('lineAudioReview lists takes newest first and flags the selected one', () => {
  const line = {
    takes: [
      { id: 'a', filename: 'old.wav', created_at: '2026-01-01T00:00:00Z', selected: false },
      { id: 'b', filename: 'new.wav', created_at: '2026-01-02T00:00:00Z', selected: true },
    ],
  }
  const view = lineAudioReview(line)
  assert.deepEqual(view.takes.map((t) => t.id), ['b', 'a'])
  assert.equal(view.takes[0].is_selected, true)
  assert.equal(view.takes[1].is_selected, false)
  assert.equal(view.selectedId, 'b')
  assert.deepEqual(view.failedAttempts, [])
  assert.equal(view.running, null)
})

test('lineAudioReview keeps failed generations as failures, never playable', () => {
  const line = {
    takes: [],
    generations: [
      { job_id: 'j1', status: 'failed', error: 'OOM' },
      { job_id: 'j2', status: 'queued' },
    ],
  }
  const view = lineAudioReview(line)
  assert.equal(view.takes.length, 0)
  assert.deepEqual(view.failedAttempts, [{ jobId: 'j1', error: 'OOM' }])
  assert.deepEqual(view.running, { jobId: 'j2', status: 'queued' })
})

test('lineAudioReview defaults a failed generation without an error message', () => {
  const view = lineAudioReview({ generations: [{ job_id: 'j9', status: 'failed' }] })
  assert.deepEqual(view.failedAttempts, [{ jobId: 'j9', error: 'Generation failed.' }])
})

test('lineAudioReview tolerates missing fields and unplayable takes', () => {
  const view = lineAudioReview(null)
  assert.deepEqual(view.takes, [])
  const view2 = lineAudioReview({ takes: [{ id: 'x' }] })
  assert.equal(view2.takes[0].playable, false)
})

test('running job label reads the helper jobId contract, never "undefined"', () => {
  assert.equal(runningJobLabel({ jobId: 'j2', status: 'queued' }), 'Generation running (job j2).')
  assert.equal(runningJobLabel({ jobId: null, status: 'queued' }), 'Generation running.')
  assert.equal(runningJobLabel(null), null)
  assert.doesNotMatch(runningJobLabel({ status: 'queued' }), /undefined/)
})

test('lineAudioReview tolerates a running generation with no job id', () => {
  const view = lineAudioReview({ generations: [{ status: 'queued' }] })
  assert.deepEqual(view.running, { jobId: null, status: 'queued' })
  assert.equal(runningJobLabel(view.running), 'Generation running.')
})

test('lineAudioReview never reports a completed generation as running', () => {
  const view = lineAudioReview({
    takes: [{ id: 't1', filename: 'a.wav', created_at: '2026-01-01T00:00:00Z', selected: true }],
    generations: [{ job_id: 'j1', status: 'completed' }],
  })
  assert.equal(view.running, null)
  assert.deepEqual(view.takes.map((t) => t.id), ['t1'])
})

test('lineAudioReview handles a failed generation without a job id', () => {
  const view = lineAudioReview({ generations: [{ status: 'failed', error: 'OOM' }] })
  assert.deepEqual(view.failedAttempts, [{ jobId: null, error: 'OOM' }])
})

test('audioReviewFetchKey re-reads on a new signal or local reload, and stays stable otherwise', () => {
  const base = audioReviewFetchKey('f1', 0, 0)
  assert.equal(audioReviewFetchKey('f1', 0, 0), base, 'same inputs must not trigger a duplicate fetch')
  assert.notEqual(audioReviewFetchKey('f2', 0, 0), base, 'another film is a different artifact')
  assert.notEqual(audioReviewFetchKey('f1', 1, 0), base, 'a take attached upstream bumps the signal')
  assert.notEqual(audioReviewFetchKey('f1', 0, 1), base, 'a confirmed selection reloads once')
  assert.equal(audioReviewFetchKey(undefined, undefined, undefined), ':0:0')
})

test('a newly attached take appears newest first and keeps the prior selection', () => {
  const oldTake = { id: 't_old', filename: 'old.wav', created_at: '2026-01-01T00:00:00Z', selected: true }
  assert.equal(lineAudioReview({ takes: [oldTake] }).selectedId, 't_old')
  const after = lineAudioReview({
    takes: [oldTake, { id: 't_new', filename: 'new.wav', created_at: '2026-01-02T00:00:00Z', selected: false }],
    generations: [{ job_id: 'j3', status: 'completed' }],
  })
  assert.deepEqual(after.takes.map((t) => t.id), ['t_new', 't_old'])
  assert.equal(after.selectedId, 't_old', 'attach does not steal the selection')
  assert.equal(after.running, null)
})

test('a failed generation adds no playable take after a reload', () => {
  const view = lineAudioReview({ takes: [], generations: [{ job_id: 'j4', status: 'failed', error: 'Out of memory' }] })
  assert.equal(view.takes.length, 0)
  assert.deepEqual(view.failedAttempts, [{ jobId: 'j4', error: 'Out of memory' }])
})

test('voiceSummary joins only the fields that exist', () => {
  assert.equal(voiceSummary(null), null)
  assert.equal(voiceSummary({}), null)
  assert.equal(voiceSummary({ voice_id: 'v1', language: 'en', style: 'gravelly' }), 'voice_id: v1 · language: en · style: gravelly')
})
