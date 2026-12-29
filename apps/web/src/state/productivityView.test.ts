import { describe, expect, it } from 'vitest'
import type { Approval, Notification, Task } from '../types/contracts'
import type { ReviewedArtifact } from '../types/results'
import type { Reminder } from './useRemindersState'
import { briefingPeriod, formatReminderTime, groupNotifications, summarizeWorkspace, supportsReminderZone } from './productivityView'

describe('Inbox productivity', () => {
  it('renders persisted zones unsupported by the browser with a labeled UTC fallback', () => {
    const due = '2026-03-07T14:00:00Z'
    const utc = new Intl.DateTimeFormat(undefined, {
      timeZone: 'UTC', dateStyle: 'medium', timeStyle: 'short',
    }).format(new Date(due))
    for (const zone of ['localtime', 'Unknown/Zone']) {
      expect(supportsReminderZone(zone)).toBe(false)
      expect(formatReminderTime(due, zone)).toBe(`${utc} (UTC · ${zone} unavailable)`)
    }
    expect(supportsReminderZone('America/New_York')).toBe(true)
    expect(formatReminderTime(due, 'America/New_York')).toContain('(America/New_York)')
  })

  it('scopes current attention and period outcomes to actual records', () => {
    const now = new Date(2026, 2, 8, 12).getTime()
    const recent = new Date(now - 60_000).toISOString()
    const future = new Date(now + 60_000).toISOString()
    const old = new Date(2026, 1, 8, 12).toISOString()
    const task = (fields: Partial<Task>): Task => ({
      id: 'fixture', schemaVersion: '1.0', title: 'Fixture', description: '', request: '',
      parentTaskId: null, childTaskIds: [], projectId: 'alpha', createdBy: 'local-user',
      assignedManagerId: null, assignedAgentIds: [], priority: 'medium', status: 'queued',
      progress: 0, statusMessage: '', dependencies: [], blockedBy: [], approvalIds: [],
      artifactIds: [], result: null, error: null, retryCount: 0, maxRetries: 2,
      createdAt: recent, startedAt: null, updatedAt: recent, completedAt: null, ...fields,
    })
    const tasks = [
      { id: 'blocked', projectId: 'alpha', status: 'waiting', blockedBy: ['other'], priority: 'high' },
      { id: 'complete', projectId: 'alpha', status: 'completed', completedAt: recent },
      { id: 'task-completed', projectId: 'alpha', status: 'completed', completedAt: recent },
      { id: 'old', projectId: 'alpha', status: 'completed', completedAt: old },
      { id: 'undated', projectId: 'alpha', status: 'completed', completedAt: null },
      { id: 'other', projectId: 'beta', status: 'completed', completedAt: recent },
    ].map(item => task(item as Partial<Task>))
    const reminders = [
      { id: 'due', projectId: 'alpha', state: 'active', dueAt: recent },
      { id: 'snoozed', projectId: 'alpha', state: 'active', dueAt: recent, snoozedUntil: future },
      { id: 'paused', projectId: 'alpha', state: 'paused', dueAt: recent },
      { id: 'out-of-scope', projectId: 'beta', state: 'active', dueAt: recent },
    ] as Reminder[]
    const approvals = [
      { id: 'expired', taskId: 'blocked', status: 'pending', expiresAt: recent },
      { id: 'demo', taskId: 'task-failed', status: 'pending', expiresAt: future },
      { id: 'live', taskId: 'blocked', status: 'pending', expiresAt: future },
    ] as Approval[]
    const accepted = [
      { id: 'record', taskId: 'complete', review: { decision: 'accept', reviewedAt: recent } },
      { id: 'other', taskId: 'other', review: { decision: 'accept', reviewedAt: recent } },
    ] as ReviewedArtifact[]
    const result = summarizeWorkspace({
      tasks, reminders, approvals, accepted, reviews: [], project: 'alpha', now, period: briefingPeriod(now, 'today'),
    })
    expect(result.open.map(item => item.id)).toEqual(['blocked'])
    expect(result.blocked.map(item => item.id)).toEqual(['blocked'])
    expect(result.overdue.map(item => item.id)).toEqual(['due'])
    expect(result.upcoming.map(item => item.id)).toEqual(['snoozed'])
    expect(result.completed.map(item => item.id)).toEqual(['complete'])
    expect(result.approvals.map(item => item.id)).toEqual(['live'])
    expect(result.accepted.map(item => item.id)).toEqual(['record'])
    expect(briefingPeriod(now, 'yesterday').end).toBe(briefingPeriod(now, 'today').start)
  })

  it('groups only identical informational notifications and retains each record', () => {
    const common = { title: 'Run completed', message: 'Saved', taskId: 'task', createdAt: '2026-01-01T00:00:00Z', isRead: false }
    const items: Notification[] = [
      { ...common, id: 'first', level: 'info' },
      { ...common, id: 'second', level: 'info', isRead: true },
      { ...common, id: 'different', level: 'info', taskId: 'other' },
      { ...common, id: 'warn1', level: 'warning' },
      { ...common, id: 'warn2', level: 'warning' },
    ]
    expect(groupNotifications(items, true).map(group => group.map(item => item.id))).toEqual([
      ['warn1'], ['warn2'], ['different'], ['first', 'second'],
    ])
    expect(groupNotifications(items, false)).toHaveLength(5)
  })
})
