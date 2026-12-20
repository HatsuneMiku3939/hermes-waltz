import assert from 'node:assert/strict'
import test from 'node:test'
import {
  appendRuleDraft,
  formatRuleListSummary,
  patchRuleDraft,
  removeRuleDraft,
  toggleRuleDraftSource,
  validateRuleList,
} from '../src/components/route-card/ruleHelpers.mjs'

test('rule draft mutation helpers preserve immutability and enforce maxCount', () => {
  const initial = [{ id: 'r1', title: 'VIP', enabled: true, sources: ['gmail'], instruction: 'Act' }]
  const appended = appendRuleDraft(initial, 2, () => ({
    id: '',
    title: '',
    enabled: true,
    sources: [],
    instruction: '',
  }))
  assert.equal(appended.length, 2)
  assert.equal(initial.length, 1)

  const capped = appendRuleDraft(appended, 2, () => ({ id: 'r3' }))
  assert.equal(capped, appended)

  const patched = patchRuleDraft(appended, 1, { title: 'Urgent' })
  assert.equal(patched[1].title, 'Urgent')
  assert.equal(appended[1].title, '')

  const addedSource = toggleRuleDraftSource(patched, 1, 'gmail', true)
  assert.deepEqual(addedSource[1].sources, ['gmail'])
  const removedSource = toggleRuleDraftSource(addedSource, 1, 'gmail', false)
  assert.deepEqual(removedSource[1].sources, [])

  const removed = removeRuleDraft(removedSource, 0)
  assert.equal(removed.length, 1)
  assert.equal(removed[0].title, 'Urgent')
})

test('validateRuleList enforces count, title, instruction limits and preserves labels', () => {
  const opts = {
    pluralLabel: 'Triage Rules',
    singularLabel: 'Triage Rule',
    maxCount: 2,
    maxTitleLength: 10,
    maxInstructionLength: 20,
  }

  assert.deepEqual(
    validateRuleList([{}, {}, {}], opts),
    { ok: false, error: 'Triage Rules must contain at most 2 rules.' }
  )
  assert.deepEqual(
    validateRuleList([{ title: '   ', instruction: 'Do it' }], opts),
    { ok: false, error: 'Triage Rule 1 requires a non-empty title.' }
  )
  assert.deepEqual(
    validateRuleList([{ title: '12345678901', instruction: 'Do it' }], opts),
    { ok: false, error: 'Triage Rule "12345678901" title must be at most 10 characters.' }
  )
  assert.deepEqual(
    validateRuleList([{ title: 'VIP', instruction: '   ' }], opts),
    { ok: false, error: 'Triage Rule "VIP" requires a non-empty instruction.' }
  )
  assert.deepEqual(
    validateRuleList([{ title: 'VIP', instruction: 'x'.repeat(21) }], opts),
    { ok: false, error: 'Triage Rule "VIP" instruction must be at most 20 characters.' }
  )

  const ok = validateRuleList(
    [
      { id: ' r-1 ', title: ' VIP ', enabled: true, sources: ['gmail', 'gmail'], instruction: ' Notify ' },
      { id: '   ', title: 'Quiet', enabled: false, sources: [], instruction: 'Mute' },
    ],
    opts
  )
  assert.deepEqual(ok, {
    ok: true,
    value: [
      { id: 'r-1', title: 'VIP', enabled: true, sources: ['gmail'], instruction: 'Notify' },
      { title: 'Quiet', enabled: false, sources: [], instruction: 'Mute' },
    ],
  })
})

test('formatRuleListSummary matches empty, partial, and >3 truncation formatting', () => {
  assert.deepEqual(formatRuleListSummary([], 'rule'), {
    total: 0,
    activeCount: 0,
    summary: '0 configured',
  })

  assert.deepEqual(
    formatRuleListSummary(
      [
        { title: 'One', enabled: true },
        { title: 'Two', enabled: false },
        { title: 'Three', enabled: true },
        { title: 'Four', enabled: true },
        { title: '', enabled: true },
      ],
      'rule'
    ),
    {
      total: 5,
      activeCount: 4,
      summary: '4/5 active · One, Three, Four +1',
    }
  )

  assert.deepEqual(
    formatRuleListSummary(
      [
        { title: 'One', enabled: true },
        { title: 'Two', enabled: true },
      ],
      'rule'
    ),
    {
      total: 2,
      activeCount: 2,
      summary: '2 active · One, Two',
    }
  )

  assert.deepEqual(
    formatRuleListSummary([{ title: '', enabled: false }], 'action'),
    {
      total: 1,
      activeCount: 0,
      summary: '0/1 active · action-1',
    }
  )
})
