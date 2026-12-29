import type { Approval, Notification, Task } from '../types/contracts'
import type { ReviewedArtifact, ResultReviewItem } from '../types/results'
import type { Reminder } from './useRemindersState'
import { isSeededGoal } from './goalProvenance'
import { matchesQuestion, recordedCompletions } from './workspaceQuestions'

export function reminderTime(reminder: Reminder) {
  return Date.parse(reminder.snoozedUntil ?? reminder.dueAt)
}

function reminderFormatter(timeZone: string) {
  try {
    return new Intl.DateTimeFormat(undefined, { timeZone, dateStyle: 'medium', timeStyle: 'short' })
  } catch (error) {
    if (error instanceof RangeError) return null
    throw error
  }
}

export function supportsReminderZone(timeZone: string) {
  return reminderFormatter(timeZone) !== null
}

export function formatReminderTime(date: string, timeZone: string) {
  const formatter = reminderFormatter(timeZone)
  const instant = new Date(date)
  if (formatter) return `${formatter.format(instant)} (${timeZone})`
  return `${reminderFormatter('UTC')!.format(instant)} (UTC · ${timeZone} unavailable)`
}

export function briefingPeriod(now: number, period: 'today' | 'yesterday' | 'week') {
  const start = new Date(now)
  start.setHours(0, 0, 0, 0)
  if (period === 'yesterday') {
    const end = start.getTime()
    start.setDate(start.getDate() - 1)
    return { start: start.getTime(), end }
  }
  if (period === 'week') start.setDate(start.getDate() - 6)
  return { start: start.getTime(), end: now + 1 }
}

const priority = { urgent: 0, high: 1, medium: 2, low: 3 }
export function summarizeWorkspace({
  approvals, tasks, reminders, reviews, accepted, project, now, period, includeDemo = false,
}: {
  approvals: Approval[]; tasks: Task[]; reminders: Reminder[]; reviews: ResultReviewItem[]
  accepted: ReviewedArtifact[]; project: string; now: number
  period: ReturnType<typeof briefingPeriod>; includeDemo?: boolean
}) {
  const visible = (taskId: string) => includeDemo || !isSeededGoal(taskId)
  const scopedTasks = tasks.filter(task => visible(task.id) && (!project || task.projectId === project))
  const scope = new Set(scopedTasks.map(task => task.id))
  const inScope = (taskId: string) => visible(taskId) && (!project || scope.has(taskId))
  const inPeriod = (value: string) => {
    const at = Date.parse(value)
    return at >= period.start && at < period.end
  }
  const open = scopedTasks.filter(task => !['completed', 'cancelled'].includes(task.status))
  const blocked = open.filter(task => matchesQuestion(task, 'blocked') || task.status === 'failed')
    .sort((a, b) => priority[a.priority] - priority[b.priority] || a.title.localeCompare(b.title))
  const liveReminders = reminders
    .filter(item => item.state === 'active' && (!project || item.projectId === project))
    .sort((a, b) => reminderTime(a) - reminderTime(b))
  return {
    open, blocked,
    overdue: liveReminders.filter(item => reminderTime(item) <= now),
    upcoming: liveReminders.filter(item => reminderTime(item) > now),
    approvals: approvals.filter(item => inScope(item.taskId) && item.status === 'pending' && Date.parse(item.expiresAt) > now)
      .sort((a, b) => Date.parse(a.expiresAt) - Date.parse(b.expiresAt)),
    reviews: reviews.filter(item => inScope(item.execution.taskId)),
    completed: recordedCompletions(scopedTasks).filter(task => inPeriod(task.completedAt!)),
    accepted: accepted.filter(item => inScope(item.taskId) && item.review.decision === 'accept' && inPeriod(item.review.reviewedAt))
      .sort((a, b) => Date.parse(b.review.reviewedAt) - Date.parse(a.review.reviewedAt)),
  }
}

export function groupNotifications(items: Notification[], group: boolean) {
  const actionable = (item: Notification) => !['info', 'success'].includes(item.level)
  const ordered = [...items].sort((a, b) =>
    Number(actionable(b)) - Number(actionable(a)) ||
    Number(a.isRead) - Number(b.isRead) ||
    Date.parse(b.createdAt) - Date.parse(a.createdAt) || a.id.localeCompare(b.id))
  const groups = new Map<string, [Notification, ...Notification[]]>()
  for (const item of ordered) {
    const key = group && !actionable(item)
      ? JSON.stringify([item.level, item.title, item.message, item.taskId])
      : item.id
    const matches = groups.get(key)
    if (matches) matches.push(item)
    else groups.set(key, [item])
  }
  return [...groups.values()]
}
