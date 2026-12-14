import { endpointData, now, tasks } from './sampleRecords'
import type { Goal } from '../types/goals'

const drafts: Goal[] = ['Outline a product launch', 'Prepare a weekly research brief', 'Review the release checklist'].map((title, index) => ({
  id: 'sample-' + index, conversationId: 'thread-' + index, taskId: 'draft-' + index,
  title, createdAt: now, disposition: 'draft',
  messages: [{ id: 'message-' + index, role: 'user', content: title, createdAt: now }],
}))

const records: Record<string, unknown> = {
  ...endpointData,
  '/api/tasks': [...tasks.map(task => ({ ...task, projectId: 'research' })), ...drafts.map((goal, index) => ({
    ...tasks[0], projectId: index === 0 ? 'product-launch' : index === 1 ? 'research' : null, id: goal.taskId, title: goal.title, description: goal.title, request: goal.title,
    childTaskIds: [], assignedAgentIds: [], approvalIds: [], startedAt: null, progress: 0,
    status: 'queued', statusMessage: 'Draft only',
  }))],
  '/api/results/operator': null,
  '/api/identity/agents': [],
  '/api/goal-planning/operator': null,
  '/api/goal-planning/policy': null,
  '/api/goals': drafts,
  ...Object.fromEntries(drafts.map(goal => ['/api/goals/' + goal.id, goal])),
}

export function sampleRecord(path: string, method = 'GET') {
  const key = path.split('?')[0]!
  if (method !== 'GET' || !Object.hasOwn(records, key)) {
    throw new Error('Unavailable in this read-only preview.')
  }
  return structuredClone(records[key])
}
