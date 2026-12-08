import { test } from 'node:test'
import assert from 'node:assert/strict'
import { compactScales } from './apiCallView.js'

test('compact request preserves every question and the original wire payload', () => {
  const criteria = ['Poor', 'Good']
  const body = { model: 'kev', questions: { R1: { criteria, instructions: 'Rule one' }, R2: { criteria, instructions: 'Rule two' }, R3: { criteria: ['No', 'Yes'] } } }
  const before = JSON.stringify(body)
  const compact = compactScales(body, 'request')
  assert.deepEqual(compact.shared_criteria.scale_1, criteria)
  assert.deepEqual(compact.questions.R1.criteria, { $ref: '#/shared_criteria/scale_1' })
  assert.deepEqual(compact.questions.R2.criteria, compact.questions.R1.criteria)
  assert.deepEqual(compact.questions.R3.criteria, ['No', 'Yes'])
  assert.equal(JSON.stringify(body), before)
  assert.equal(compact.questions.R1.instructions, 'Rule one')
})

test('response factoring retains scores, probabilities and confidence', () => {
  const answer = { legend: { 0: 'Poor', 1: 'Good' }, score: .8, confidence: .6, probabilities: { 0: .2, 1: .8 } }
  const body = { answers: { R1: answer, R2: { ...answer, score: .9 } } }
  const compact = compactScales(body, 'response')
  assert.deepEqual(compact.shared_legends.scale_1, answer.legend)
  assert.equal(compact.answers.R2.score, .9)
  assert.deepEqual(compact.answers.R1.probabilities, answer.probabilities)
  assert.equal(compact.answers.R1.confidence, .6)
})

test('empty, truncated, and non-repeated payloads stay intact', () => {
  for (const body of [null, 'error', { truncated: true, preview: 'body' }, { questions: { R1: { criteria: ['Low', 'High'] } } }]) {
    assert.equal(compactScales(body, 'request'), body)
  }
})
