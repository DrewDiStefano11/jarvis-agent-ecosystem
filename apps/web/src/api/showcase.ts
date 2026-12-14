import { endpointData, now, tasks, auditEvents } from './sampleRecords'
import type { Goal } from '../types/goals'
import type { Artifact, Task } from '../types/contracts'

const drafts: Goal[] = [
  {
    id: 'sample-0',
    conversationId: 'thread-0',
    taskId: 'draft-0',
    title: 'Design next-gen conversational UX for Jarvis command workspace',
    createdAt: '2026-01-15T13:10:00Z',
    disposition: 'draft',
    messages: [{ id: 'message-0', role: 'user', content: 'Design next-gen conversational UX for Jarvis command workspace with Linear-style project views and Obsidian memory graph.', createdAt: '2026-01-15T13:10:00Z' }],
  },
  {
    id: 'sample-1',
    conversationId: 'thread-1',
    taskId: 'draft-1',
    title: 'Audit FitCore workout planner onboarding and API latency',
    createdAt: '2026-01-15T12:25:00Z',
    disposition: 'draft',
    messages: [{ id: 'message-1', role: 'user', content: 'Review FitCore workout planner onboarding flow and recommend highest-priority improvements.', createdAt: '2026-01-15T12:25:00Z' }],
  },
  {
    id: 'sample-2',
    conversationId: 'thread-2',
    taskId: 'draft-2',
    title: 'Research zero-capital B2B electrical estimating automation tools',
    createdAt: '2026-01-15T11:40:00Z',
    disposition: 'draft',
    messages: [{ id: 'message-2', role: 'user', content: 'Research zero-capital software opportunities in B2B electrical estimating and scheduling.', createdAt: '2026-01-15T11:40:00Z' }],
  },
  {
    id: 'sample-3',
    conversationId: 'thread-3',
    taskId: 'draft-3',
    title: 'Verify release checklist and recovery checkpoints before deployment',
    createdAt: '2026-01-15T10:15:00Z',
    disposition: 'draft',
    messages: [{ id: 'message-3', role: 'user', content: 'Prepare the release checklist and verify outbox recovery gates.', createdAt: '2026-01-15T10:15:00Z' }],
  },
]

const showcaseTasks: Task[] = [
  ...tasks.map(task => ({ ...task, projectId: 'research' })),
  {
    ...tasks[0]!,
    id: drafts[0]!.taskId,
    parentTaskId: null,
    childTaskIds: [],
    projectId: 'jarvis-platform',
    title: drafts[0]!.title,
    description: 'Sample showcase record: UI/UX overhaul and shell navigation refinements.',
    request: drafts[0]!.messages[0]!.content,
    assignedAgentIds: ['jarvis', 'atlas'],
    approvalIds: [],
    status: 'in_progress',
    progress: 65,
    statusMessage: 'Demonstration · Active design sprint',
    updatedAt: '2026-01-15T13:55:00Z',
  },
  {
    ...tasks[0]!,
    id: drafts[1]!.taskId,
    parentTaskId: null,
    childTaskIds: [],
    projectId: 'fitcore-app',
    title: drafts[1]!.title,
    description: 'Sample showcase record: FitCore onboarding improvements.',
    request: drafts[1]!.messages[0]!.content,
    assignedAgentIds: ['scout'],
    approvalIds: [],
    status: 'completed',
    progress: 100,
    statusMessage: 'Demonstration · Completed review checklist',
    updatedAt: '2026-01-15T13:20:00Z',
    completedAt: '2026-01-15T13:20:00Z',
    result: 'Completed FitCore onboarding audit (sample demonstration record).',
  },
  {
    ...tasks[0]!,
    id: drafts[2]!.taskId,
    parentTaskId: null,
    childTaskIds: [],
    projectId: 'business-lab',
    title: drafts[2]!.title,
    description: 'Sample showcase record: Zero-capital venture research.',
    request: drafts[2]!.messages[0]!.content,
    assignedAgentIds: ['scout', 'archive'],
    approvalIds: [],
    status: 'under_review',
    progress: 90,
    statusMessage: 'Demonstration · Awaiting operator review',
    updatedAt: '2026-01-15T12:45:00Z',
  },
  {
    ...tasks[0]!,
    id: drafts[3]!.taskId,
    parentTaskId: null,
    childTaskIds: [],
    projectId: 'jarvis-platform',
    title: drafts[3]!.title,
    description: 'Sample showcase record: Pre-release recovery checklist.',
    request: drafts[3]!.messages[0]!.content,
    assignedAgentIds: ['sentinel'],
    approvalIds: [],
    status: 'queued',
    progress: 0,
    statusMessage: 'Draft only · Queued in showcase',
    startedAt: null,
    updatedAt: '2026-01-15T10:15:00Z',
  },
]

const showcaseArtifacts: Artifact[] = [
  {
    id: 'artifact-demo-1',
    taskId: drafts[1]!.taskId,
    name: 'fitcore-onboarding-audit.md',
    type: 'markdown',
    summary: 'Sample demonstration report summarizing FitCore onboarding friction points.',
    simulatedPath: 'showcase://fitcore-onboarding-audit.md',
    createdAt: '2026-01-15T13:20:00Z',
  },
]

const records: Record<string, unknown> = {
  ...endpointData,
  '/api/tasks': showcaseTasks,
  '/api/artifacts': showcaseArtifacts,
  '/api/audit-events': [
    ...auditEvents,
    {
      id: 'audit-2',
      timestamp: '2026-01-15T13:20:00Z',
      eventType: 'task.completed',
      actorAgentId: 'scout',
      taskId: drafts[1]!.taskId,
      previousState: 'under_review',
      newState: 'completed',
      summary: 'FitCore onboarding audit marked completed (sample)',
      correlationId: 'demo-2',
      sequenceNumber: 2,
      payload: { simulated: true },
      artifactIds: ['artifact-demo-1'],
      approvalId: null,
    },
  ],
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
