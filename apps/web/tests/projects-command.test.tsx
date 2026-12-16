import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { Projects } from '../src/pages/Projects'
import { useAppStore } from '../src/state/AppStore'

vi.mock('../src/state/AppStore', () => ({ useAppStore: vi.fn() }))

function makeStore(overrides: Partial<ReturnType<typeof useAppStore>> = {}) {
  return {
    goals: {
      items: [
        {
          id: 'goal-1',
          conversationId: 'conv-1',
          taskId: 'jp-root',
          title: 'Design Jarvis Platform',
          disposition: 'draft',
          createdAt: '2026-12-15T09:00:00Z',
          messages: [{ id: 'm1', role: 'user', content: 'Design platform', createdAt: '2026-12-15T09:00:00Z' }],
        },
      ],
      selected: null,
      pending: null,
      busy: false,
      loading: false,
      error: '',
      historyError: '',
      refresh: vi.fn().mockResolvedValue(undefined),
      newConversation: vi.fn(),
      open: vi.fn().mockResolvedValue(undefined),
      loadOlder: vi.fn(),
      hasOlder: false,
      submit: vi.fn(),
      planning: {
        policy: null,
        admissions: {},
        busy: false,
        refresh: vi.fn().mockResolvedValue(undefined),
        inspect: vi.fn().mockResolvedValue(undefined),
        retry: vi.fn(),
      },
    },
    tasks: [
      {
        id: 'biz-1',
        title: 'Market channel audit',
        description: 'Zero capital channels',
        request: 'Analyze organic channels',
        parentTaskId: null,
        childTaskIds: [],
        projectId: 'business-lab',
        createdBy: 'operator',
        assignedManagerId: 'jarvis',
        assignedAgentIds: ['scout', 'venture'],
        priority: 'high',
        status: 'completed',
        progress: 100,
        statusMessage: 'Accepted matrix',
        dependencies: [],
        blockedBy: [],
        approvalIds: [],
        artifactIds: ['art-biz-1'],
        result: 'Done',
        error: null,
        retryCount: 0,
        maxRetries: 2,
        createdAt: '2026-12-10T09:00:00Z',
        startedAt: '2026-12-10T09:05:00Z',
        updatedAt: '2026-12-14T12:00:00Z',
        completedAt: '2026-12-14T12:00:00Z',
        schemaVersion: '1.0',
      },
      {
        id: 'biz-2',
        title: 'Bid scope validator',
        description: 'Addendum QA',
        request: 'Build validator',
        parentTaskId: null,
        childTaskIds: [],
        projectId: 'business-lab',
        createdBy: 'operator',
        assignedManagerId: 'jarvis',
        assignedAgentIds: ['venture'],
        priority: 'high',
        status: 'waiting_for_approval',
        progress: 80,
        statusMessage: 'Awaiting operator gate',
        dependencies: [],
        blockedBy: [],
        approvalIds: ['app-biz'],
        artifactIds: [],
        result: null,
        error: null,
        retryCount: 0,
        maxRetries: 2,
        createdAt: '2026-12-12T09:00:00Z',
        startedAt: '2026-12-12T09:05:00Z',
        updatedAt: '2026-12-15T11:00:00Z',
        completedAt: null,
        schemaVersion: '1.0',
      },
      {
        id: 'jp-root',
        title: 'Build conversational AI OS workspace',
        description: 'Primary platform deliverable',
        request: 'Build AI OS',
        parentTaskId: null,
        childTaskIds: ['jp-child'],
        projectId: 'jarvis-platform',
        createdBy: 'operator',
        assignedManagerId: 'jarvis',
        assignedAgentIds: ['jarvis', 'atlas'],
        priority: 'urgent',
        status: 'in_progress',
        progress: 72,
        statusMessage: 'Refining Projects Command Center',
        dependencies: [],
        blockedBy: [],
        approvalIds: [],
        artifactIds: [],
        result: null,
        error: null,
        retryCount: 0,
        maxRetries: 2,
        createdAt: '2026-12-13T09:00:00Z',
        startedAt: '2026-12-13T09:05:00Z',
        updatedAt: '2026-12-15T12:00:00Z',
        completedAt: null,
        schemaVersion: '1.0',
      },
      {
        id: 'jp-child',
        title: 'Milestone Roadmap layout engine',
        description: 'Full-space SVG roadmap',
        request: 'Build layout engine',
        parentTaskId: 'jp-root',
        childTaskIds: [],
        projectId: 'jarvis-platform',
        createdBy: 'operator',
        assignedManagerId: 'jarvis',
        assignedAgentIds: ['atlas'],
        priority: 'high',
        status: 'completed',
        progress: 100,
        statusMessage: 'Verified layout',
        dependencies: [],
        blockedBy: [],
        approvalIds: [],
        artifactIds: [],
        result: 'Shipped',
        error: null,
        retryCount: 0,
        maxRetries: 2,
        createdAt: '2026-12-13T10:00:00Z',
        startedAt: '2026-12-13T10:05:00Z',
        updatedAt: '2026-12-15T10:00:00Z',
        completedAt: '2026-12-15T10:00:00Z',
        schemaVersion: '1.0',
      },
      {
        id: 'fc-blocked',
        title: 'Resolve offline sync conflict',
        description: 'Sequence drift on replay',
        request: 'Fix offline sync',
        parentTaskId: null,
        childTaskIds: [],
        projectId: 'fitcore-app',
        createdBy: 'operator',
        assignedManagerId: 'jarvis',
        assignedAgentIds: ['sentinel'],
        priority: 'urgent',
        status: 'failed',
        progress: 35,
        statusMessage: 'Reproducible timestamp skew',
        dependencies: [],
        blockedBy: [],
        approvalIds: [],
        artifactIds: [],
        result: null,
        error: { code: 'SYNC_DRIFT', message: 'Monotonic vector check required.' },
        retryCount: 1,
        maxRetries: 2,
        createdAt: '2026-12-13T09:00:00Z',
        startedAt: '2026-12-13T09:10:00Z',
        updatedAt: '2026-12-15T09:00:00Z',
        completedAt: null,
        schemaVersion: '1.0',
      },
    ],
    agents: [
      { id: 'jarvis', name: 'Jarvis', role: 'Executive Coordinator', status: 'in_progress' },
      { id: 'atlas', name: 'Atlas', role: 'Systems Architect', status: 'in_progress' },
      { id: 'scout', name: 'Scout', role: 'Market Researcher', status: 'idle' },
      { id: 'venture', name: 'Venture', role: 'Business Lead', status: 'waiting_for_approval' },
      { id: 'sentinel', name: 'Sentinel', role: 'Verification Lead', status: 'failed' },
    ],
    approvals: [
      {
        id: 'app-biz',
        taskId: 'biz-2',
        requestedByAgentId: 'venture',
        actionType: 'publish',
        title: 'Approve scope-gap checklist publish',
        status: 'pending',
        riskLevel: 'yellow',
      },
    ],
    artifacts: [
      { id: 'art-biz-1', taskId: 'biz-1', name: 'Channels.md', type: 'markdown', summary: 'Organic matrix', simulatedPath: 'Channels.md', createdAt: '2026-12-14T12:00:00Z' },
    ],
    auditEvents: [],
    results: { items: [], artifacts: [] },
    connection: 'connected',
    error: '',
    resyncRequired: false,
    selectTask: vi.fn(),
    selectAgent: vi.fn(),
    ...overrides,
  } as unknown as ReturnType<typeof useAppStore>
}

function renderProjects(initialEntry = '/projects') {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <Routes>
        <Route path="/projects" element={<Projects />} />
      </Routes>
    </MemoryRouter>,
  )
}

describe('Projects Command Center & Milestone Roadmap', () => {
  beforeEach(() => {
    localStorage.clear()
    vi.mocked(useAppStore).mockReturnValue(makeStore())
  })

  it('renders Portfolio Constellation, ProjectsAtmosphereCanvas, and interactive Milestone Roadmap', () => {
    renderProjects()

    expect(screen.getByRole('heading', { name: 'Projects' })).toBeInTheDocument()
    expect(document.querySelector('.projects-atmosphere-canvas')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Milestone Roadmap' })).toBeInTheDocument()

    const milestoneBtn = screen.getByRole('button', { name: /Bid scope validator/i })
    fireEvent.click(milestoneBtn)

    const dock = screen.getByRole('region', { name: /Selected milestone: Bid scope validator/i })
    expect(within(dock).getByText(/Approve scope-gap checklist publish/i)).toBeInTheDocument()

    fireEvent.click(within(dock).getByRole('button', { name: /Inspect task/i }))
    expect(vi.mocked(useAppStore).mock.results[0]!.value.selectTask).toHaveBeenCalledWith('biz-2')
  })

  it('switches projects cleanly, highlights dependency links, and supports keyboard navigation', () => {
    renderProjects()

    fireEvent.click(screen.getByRole('button', { name: /jarvis-platform/i }))
    const roadmap = screen.getByLabelText('Interactive milestone roadmap')
    const rootNode = within(roadmap).getByRole('button', { name: /Build conversational AI OS workspace/i })
    fireEvent.click(rootNode)

    const dock = screen.getByRole('region', { name: /Selected milestone: Build conversational AI OS workspace/i })
    expect(within(dock).getByRole('button', { name: /Unlocks: Milestone Roadmap layout engine/i })).toBeInTheDocument()

    // Keyboard navigation from rootNode to childNode
    fireEvent.keyDown(rootNode, { key: 'ArrowRight' })
    expect(screen.getByRole('region', { name: /Selected milestone: Milestone Roadmap layout engine/i })).toBeInTheDocument()
  })

  it('surfaces blocked reasons, switches sub-tabs & Directory view, and displays offline status honestly', () => {
    vi.mocked(useAppStore).mockReturnValue(makeStore({ connection: 'offline', error: 'API offline' }))
    renderProjects('/projects?id=fitcore-app')

    expect(screen.getByText('API offline')).toBeInTheDocument()
    const roadmap = screen.getByLabelText('Interactive milestone roadmap')
    const blockedNode = within(roadmap).getByRole('button', { name: /Resolve offline sync conflict/i })
    fireEvent.click(blockedNode)
    const dock = screen.getByRole('region', { name: /Selected milestone: Resolve offline sync conflict/i })
    expect(within(dock).getByText('Monotonic vector check required.')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /^Board$/i }))
    expect(screen.getByRole('heading', { name: 'Execution Board' })).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /^Directory$/i }))
    expect(screen.getByRole('region', { name: 'All projects directory' })).toBeInTheDocument()
  })

  it('renders an honest empty roadmap state when no tasks exist', () => {
    vi.mocked(useAppStore).mockReturnValue(makeStore({ tasks: [] }))
    renderProjects()
    expect(screen.getByText('No tasks in this selection.')).toBeInTheDocument()
  })
})
