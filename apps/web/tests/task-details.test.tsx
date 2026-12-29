import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, expect, test, vi } from 'vitest'
import { TaskDetails } from '../src/components/TaskDetails'
import { useAppStore } from '../src/state/AppStore'
import type { Approval, AuditEvent, Task } from '../src/types/contracts'

vi.mock('../src/state/AppStore', () => ({ useAppStore: vi.fn() }))
const task = { id: 'task-1', schemaVersion: '1.0', description: 'Request', childTaskIds: [], projectId: null, createdBy: 'operator', dependencies: [], startedAt: null, completedAt: null, title: 'First request', request: 'Review scope', priority: 'high', status: 'queued', progress: 0, statusMessage: 'Queued', parentTaskId: null, assignedAgentIds: [], assignedManagerId: null, blockedBy: [], approvalIds: ['own'], artifactIds: [], retryCount: 0, maxRetries: 2, result: null, error: null, createdAt: '2026-10-12T12:00:00Z', updatedAt: '2026-10-12T12:00:00Z' } as Task
const approval = { id: 'own', reviewedBy: null, reviewedAt: null, decisionNote: null, taskId: task.id, title: 'Own decision', status: 'pending', riskLevel: 'yellow', description: 'Decision', reason: 'Review', actionType: 'simulated_publish', requestedByAgentId: 'agent', exactActionPreview: 'Preview', affectedResources: [], expectedOutcome: 'Result', reversalMethod: 'Reset', expiresAt: '2039-01-01T00:00:00Z', createdAt: task.createdAt } as Approval
let store: ReturnType<typeof useAppStore>
beforeEach(() => {
  store = { tasks: [task, { ...task, id: 'task-10', title: 'Other request' }], selectedTaskId: task.id, agents: [], artifacts: [], approvals: [approval, { ...approval, id: 'foreign', taskId: 'task-10', title: 'Foreign task-1 decision' }], auditEvents: [], system: { emergencyStop: false }, connection: 'connected', error: null, loading: false, resyncRequired: false, lastSync: 'initial', runtime: { identities: [] }, decomposition: { record: null, error: '' }, coordination: { record: null, error: '' }, action: vi.fn().mockResolvedValue({}), refresh: vi.fn(), selectTask: vi.fn() } as unknown as typeof store
  vi.mocked(useAppStore).mockImplementation(() => store)
})

test('embedded approvals remain scoped when task IDs and free text overlap or search is cleared', async () => {
  render(<MemoryRouter><TaskDetails/></MemoryRouter>)
  await userEvent.click(screen.getByRole('button', { name: 'Approvals (1 pending)' }))
  await screen.findByRole('article', { name: 'Own decision' }, { timeout: 4000 })
  expect(screen.queryByRole('article', { name: 'Foreign task-1 decision' })).not.toBeInTheDocument()
  const search = screen.getByRole('searchbox')
  await userEvent.clear(search)
  expect(screen.queryByRole('article', { name: 'Foreign task-1 decision' })).not.toBeInTheDocument()
  await userEvent.type(search, 'foreign')
  expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument()
  await userEvent.clear(search)
  await userEvent.click(within(screen.getByRole('article', { name: 'Own decision' })).getByRole('button', { name: 'Approve' }))
  expect(store.action).toHaveBeenCalledExactlyOnceWith('/api/approvals/own/approve', { decisionNote: null })
})

test('timeline retains the latest 20 sequences despite regressing timestamps without mutating store order', () => {
  store.auditEvents = Array.from({ length: 21 }, (_, index) => ({ id: `event-${index + 1}`, taskId: task.id, sequenceNumber: index + 1, summary: `Evidence ${index + 1}`, timestamp: new Date(Date.UTC(2026, 9, 12, 12, 21 - index)).toISOString(), correlationId: 'request' }) as AuditEvent).reverse()
  store.auditEvents.push({ ...store.auditEvents[0]!, id: 'foreign-event', taskId: 'task-10', sequenceNumber: 99, summary: 'Foreign evidence' })
  const original = [...store.auditEvents]
  render(<MemoryRouter><TaskDetails/></MemoryRouter>)
  const rows = within(screen.getByRole('list')).getAllByRole('listitem')
  expect(rows).toHaveLength(20)
  expect(rows[0]).toHaveTextContent('Evidence 21')
  expect(rows[19]).toHaveTextContent('Evidence 2')
  expect(rows.map(row => within(row).getByText(/^Evidence/).textContent)).toEqual(Array.from({ length: 20 }, (_, index) => `Evidence ${21 - index}`))
  expect(screen.queryByText('Evidence 1')).not.toBeInTheDocument()
  expect(screen.queryByText('Foreign evidence')).not.toBeInTheDocument()
  expect(store.auditEvents).toEqual(original)
})

test('renders cross-entity project pill, clickable assigned agent chip, and Activity/Memory links', async () => {
  const selectAgent = vi.fn()
  store = {
    ...store,
    tasks: [{ ...task, status: 'completed', result: 'model-execution:ex-1', projectId: 'jarvis-platform', assignedAgentIds: ['scout'] }],
    agents: [{ id: 'scout', name: 'Scout', role: 'Research' }],
    results: { artifacts: [{ id: 'art-1', taskId: task.id, name: 'Briefing.md', summary: 'Accepted brief', createdAt: task.createdAt, resultHash: 'abc', review: { id: 'rev-1', executionId: 'ex-1', taskId: task.id, actorId: 'r', commandId: 'c', decision: 'accept', resultHash: 'abc', artifactId: 'art-1', correctionTaskId: null, reviewedAt: task.createdAt } }] },
    selectAgent,
  } as unknown as typeof store
  render(<MemoryRouter><TaskDetails /></MemoryRouter>)
  expect(screen.getByRole('link', { name: 'Jarvis Platform' })).toHaveAttribute('href', '/projects?id=jarvis-platform')
  expect(screen.getByRole('link', { name: 'Open deliverable in Library →' })).toHaveAttribute('href', '/library?artifact=art-1')
  expect(screen.getByRole('link', { name: 'Open accepted output in Library →' })).toHaveAttribute('href', '/library?artifact=art-1')
  expect(screen.getByRole('link', { name: 'Open in Activity →' })).toHaveAttribute('href', '/audit?task=task-1')
  await userEvent.click(screen.getByRole('button', { name: 'Scout' }))
  expect(store.selectTask).toHaveBeenCalledWith(null)
  expect(selectAgent).toHaveBeenCalledWith('scout')
})

test('result inspection links to the exact execution awaiting review', () => {
  store.tasks = [{ ...task, status: 'under_review', result: 'model-execution:exec-task-1' }]
  render(<MemoryRouter><TaskDetails/></MemoryRouter>)
  expect(screen.getByRole('link', { name: 'Read and review output in Inbox →' }))
    .toHaveAttribute('href', '/inbox?exec=exec-task-1')
})

test('a failed execution with a saved result does not imply an accepted deliverable', () => {
  store.tasks = [{ ...task, status: 'failed', result: 'model-execution:exec-task-1' }]
  store.results = { loaded: true, artifacts: [] } as unknown as typeof store.results
  render(<MemoryRouter><TaskDetails/></MemoryRouter>)
  expect(screen.queryByRole('link', { name: /open accepted outputs/i })).not.toBeInTheDocument()
  expect(screen.getByText('No accepted deliverable for this execution is in the loaded Library.')).toBeInTheDocument()
})

test('a direct task inspection discovers reviewer artifacts before deciding an accepted result is missing', () => {
  store.tasks = [{ ...task, status: 'completed', result: 'model-execution:exec-task-1' }]
  const refresh = vi.fn().mockResolvedValue(undefined)
  store.results = { refresh, loaded: false, artifacts: [] } as unknown as typeof store.results
  const view = render(<MemoryRouter initialEntries={['/tasks']}><TaskDetails/></MemoryRouter>)
  expect(refresh).toHaveBeenCalledOnce()
  expect(screen.getByText('Loading accepted output…')).toBeInTheDocument()
  expect(screen.queryByText(/No accepted deliverable/)).not.toBeInTheDocument()

  store.results = {
    ...store.results, loaded: true,
    artifacts: [
      { id: 'other-artifact', taskId: task.id, name: 'Earlier result', summary: '', review: { executionId: 'other-exec' } },
      { id: 'matching-artifact', taskId: task.id, name: 'Accepted result', summary: '', review: { executionId: 'exec-task-1' } },
    ],
  } as typeof store.results
  view.rerender(<MemoryRouter initialEntries={['/tasks']}><TaskDetails/></MemoryRouter>)
  expect(screen.getByRole('link', { name: 'Open accepted output in Library →' })).toHaveAttribute('href', '/library?artifact=matching-artifact')
  expect(refresh).toHaveBeenCalledOnce()
})
