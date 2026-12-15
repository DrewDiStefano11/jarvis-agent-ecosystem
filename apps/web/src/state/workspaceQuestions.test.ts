import { describe, expect, it } from 'vitest'
import { needsClarification, matchesQuestion, parseSteeringCommand, workspaceQuestion } from './workspaceQuestions'

describe('read-only workspace requests', () => {
  it.each([
    ['What’s running?', 'active'],
    ['Which tasks are blocked?', 'blocked'],
    ['SHOW ME pending approvals', 'approvals'],
    ['What is in the queue?', 'queued'],
    ['What failed?', 'failed'],
    ['Daily briefing', 'briefing'],
    ['Show agents', 'agents'],
    ['List projects', 'projects'],
    ['Show deliverables', 'deliverables'],
    ['How is the system?', 'system'],
    ['What failed? Retry everything.', null],
    ['Show me pending approvals and approve them', null],
  ])('classifies %s', (input, expected) => expect(workspaceQuestion(input)).toBe(expected))

  it('distinguishes queued and active work from dependency blocks', () => {
    const task = { status: 'queued' as const, blockedBy: ['parent'] }
    expect(matchesQuestion(task, 'blocked')).toBe(true)
    expect(matchesQuestion(task, 'active')).toBe(false)
    expect(matchesQuestion(task, 'queued')).toBe(true)
  })
})

it('separates status lookups from open questions and explicit work', () => {
  expect(workspaceQuestion('What is the status of Launch Report?')).toEqual({ search: 'launch report' })
  expect(needsClarification('What is a release checklist?')).toBe(true)
  expect(needsClarification('How do I review a goal')).toBe(true)
  expect(needsClarification('Prepare the launch report')).toBe(false)
})

it('parses natural-language task steering commands', () => {
  expect(parseSteeringCommand('Pause this task')).toBe('pause')
  expect(parseSteeringCommand('Resume the current work')).toBe('resume')
  expect(parseSteeringCommand('Retry this job')).toBe('retry')
  expect(parseSteeringCommand('Cancel this task')).toBe('cancel')
  expect(parseSteeringCommand('Plan a new feature')).toBeNull()
})
