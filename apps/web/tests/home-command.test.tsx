import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { Home } from '../src/pages/Home'
import { useAppStore } from '../src/state/AppStore'

vi.mock('../src/state/AppStore', () => ({ useAppStore: vi.fn() }))

function makeStore(overrides: Partial<ReturnType<typeof useAppStore>> = {}) {
  return {
    goals: {
      items: [],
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
        id: 'task-scout-1',
        title: 'Audit FitCore API latency',
        description: 'Trace response spikes',
        status: 'in_progress',
        progress: 65,
        priority: 'high',
        projectId: 'fitcore-app',
        assignedAgentIds: ['scout'],
        assignedManagerId: 'jarvis',
        blockedBy: [],
        approvalIds: [],
        artifactIds: [],
        childTaskIds: [],
        dependencies: [],
        queuedTaskIds: [],
        retryCount: 0,
        maxRetries: 2,
        result: null,
        error: null,
        createdAt: '2026-12-15T10:00:00Z',
        updatedAt: '2026-12-15T10:30:00Z',
        statusMessage: 'Running trace analysis',
      },
    ],
    agents: [
      { id: 'jarvis', name: 'Jarvis', role: 'Orchestrator', status: 'in_progress', progress: 60, departmentId: 'exec', queuedTaskIds: [], capabilities: [] },
      { id: 'atlas', name: 'Atlas', role: 'Systems Architect', status: 'idle', progress: 0, departmentId: 'arch', queuedTaskIds: [], capabilities: [] },
      { id: 'forge', name: 'Forge', role: 'Principal Builder', status: 'idle', progress: 0, departmentId: 'eng', queuedTaskIds: [], capabilities: [] },
      { id: 'scout', name: 'Scout', role: 'Research Analyst', status: 'in_progress', progress: 65, currentTaskId: 'task-scout-1', departmentId: 'res', queuedTaskIds: [], capabilities: [] },
      { id: 'venture', name: 'Venture', role: 'Opportunity Strategist', status: 'idle', progress: 0, departmentId: 'biz', queuedTaskIds: [], capabilities: [] },
      { id: 'sentinel', name: 'Sentinel', role: 'Verification & QA', status: 'idle', progress: 0, departmentId: 'qa', queuedTaskIds: [], capabilities: [] },
    ],
    approvals: [
      {
        id: 'app-pending-1',
        title: 'Approve FitCore release notes',
        status: 'pending',
        riskLevel: 'yellow',
        taskId: 'task-scout-1',
        requestedByAgentId: 'scout',
      },
    ],
    results: {
      actorId: '',
      items: [],
      artifacts: [],
      taskExecutions: {},
      loading: false,
      busy: false,
      error: '',
      refresh: vi.fn().mockResolvedValue(undefined),
      loadTask: vi.fn().mockResolvedValue(undefined),
      setup: vi.fn(),
    },
    system: { status: 'healthy', emergencyStop: false, databaseHealthy: true, schemaCurrent: true },
    connection: 'connected',
    error: null,
    resyncRequired: false,
    demoPulse: true,
    action: vi.fn().mockResolvedValue({}),
    selectedAgentId: null,
    selectedTaskId: null,
    selectTask: vi.fn(),
    selectAgent: vi.fn(),
    refresh: vi.fn().mockResolvedValue(undefined),
    ...overrides,
  } as unknown as ReturnType<typeof useAppStore>
}

describe('Home Command Interface', () => {
  beforeEach(() => {
    localStorage.clear()
    delete document.documentElement.dataset.homeImmersive
    vi.mocked(useAppStore).mockReturnValue(makeStore())
  })

  it('reacts to typing with listening core state and surfaces proactive approval signal', () => {
    render(
      <MemoryRouter>
        <Home />
      </MemoryRouter>,
    )

    expect(screen.getByRole('heading', { name: 'What can I help with?' })).toBeInTheDocument()
    expect(screen.getByText('1 approval gate')).toBeInTheDocument()

    const core = document.querySelector('.intelligence-core')
    expect(core).toHaveAttribute('data-state', 'working')

    const textarea = screen.getByLabelText('Describe your goal')
    fireEvent.change(textarea, { target: { value: 'Check deployment readiness' } })
    expect(document.querySelector('.intelligence-core')).toHaveAttribute('data-state', 'listening')
  })

  it('opens Agent Spotlight when clicking an ecosystem construct and runs Ask Jarvis query', () => {
    render(
      <MemoryRouter>
        <Home />
      </MemoryRouter>,
    )

    const scoutBtn = screen.getByRole('button', { name: /Inspect Scout construct/i })
    fireEvent.click(scoutBtn)

    const spotlight = screen.getByRole('region', { name: 'Scout ecosystem spotlight' })
    expect(within(spotlight).getByText('Audit FitCore API latency →')).toBeInTheDocument()

    fireEvent.click(within(spotlight).getByRole('button', { name: /Ask Jarvis/i }))
    expect(screen.getByRole('heading', { name: 'Status of Scout' })).toBeInTheDocument()
    expect(screen.getByText(/Audit FitCore API latency/)).toBeInTheDocument()
  })

  it('toggles Full-Screen Immersive Mode and exits on Escape', () => {
    render(
      <MemoryRouter>
        <Home />
      </MemoryRouter>,
    )

    const immersiveBtn = screen.getByRole('button', { name: 'Immersive' })
    fireEvent.click(immersiveBtn)
    expect(document.documentElement.dataset.homeImmersive).toBe('true')
    expect(document.querySelector('.chat-shell')).toHaveClass('chat-shell--immersive')

    fireEvent.keyDown(window, { key: 'Escape' })
    expect(document.documentElement.dataset.homeImmersive).toBe('false')
    expect(document.querySelector('.chat-shell')).not.toHaveClass('chat-shell--immersive')
  })

  it('persists Level 4 customization toggles and restores defaults', () => {
    render(
      <MemoryRouter>
        <Home />
      </MemoryRouter>,
    )

    fireEvent.click(screen.getByRole('button', { name: 'Customize' }))
    const dialog = screen.getByRole('dialog', { name: 'Customize Home workspace' })

    fireEvent.click(within(dialog).getByRole('button', { name: 'Compact' }))
    fireEvent.click(within(dialog).getByLabelText('Ecosystem Agent Field'))

    expect(document.querySelector('.chat-shell')).toHaveAttribute('data-home-density', 'compact')
    expect(document.querySelector('.home-ecosystem-field')).not.toBeInTheDocument()
    expect(JSON.parse(localStorage.getItem('jarvis.home.layout.v1') ?? '{}')).toMatchObject({
      density: 'compact',
      showEcosystemField: false,
    })

    fireEvent.click(within(dialog).getByRole('button', { name: 'Restore defaults' }))
    expect(document.querySelector('.chat-shell')).toHaveAttribute('data-home-density', 'balanced')
    expect(document.querySelector('.home-ecosystem-field')).toBeInTheDocument()
  })
})
