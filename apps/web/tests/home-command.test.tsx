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
        assignedAgentIds: ['scout', 'atlas'],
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
      { id: 'jarvis', name: 'Jarvis', role: 'Executive Coordinator', status: 'in_progress', progress: 60, departmentId: 'exec', queuedTaskIds: [], capabilities: [] },
      { id: 'atlas', name: 'Atlas', role: 'Lead Systems Architect', status: 'in_progress', progress: 65, currentTaskId: 'task-scout-1', departmentId: 'arch', queuedTaskIds: [], capabilities: [] },
      { id: 'forge', name: 'Forge', role: 'Lead Application Engineer', status: 'idle', progress: 0, departmentId: 'eng', queuedTaskIds: [], capabilities: [] },
      { id: 'scout', name: 'Scout', role: 'Lead Market Researcher', status: 'in_progress', progress: 65, currentTaskId: 'task-scout-1', departmentId: 'res', queuedTaskIds: [], capabilities: [] },
      { id: 'venture', name: 'Venture', role: 'Business Development Lead', status: 'idle', progress: 0, departmentId: 'biz', queuedTaskIds: [], capabilities: [] },
      { id: 'sentinel', name: 'Sentinel', role: 'Verification & Guardrails', status: 'idle', progress: 0, departmentId: 'qa', queuedTaskIds: [], capabilities: [] },
      { id: 'pulse', name: 'Pulse', role: 'Runtime & Observability', status: 'idle', progress: 0, departmentId: 'ops', queuedTaskIds: [], capabilities: [] },
      { id: 'nova', name: 'Nova', role: 'Frontend & UX Specialist', status: 'idle', progress: 0, departmentId: 'apps', queuedTaskIds: [], capabilities: [] },
      { id: 'archive', name: 'Archive', role: 'Knowledge & Memory Curator', status: 'idle', progress: 0, departmentId: 'mem', queuedTaskIds: [], capabilities: [] },
      { id: 'ledger', name: 'Ledger', role: 'Financial & Cost Analyst', status: 'idle', progress: 0, departmentId: 'fin', queuedTaskIds: [], capabilities: [] },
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

  it('renders all 10 pixel specialists, responds to typing with listening state, and surfaces proactive signal', () => {
    render(
      <MemoryRouter>
        <Home />
      </MemoryRouter>,
    )

    expect(screen.getByRole('heading', { name: 'What can I help with?' })).toBeInTheDocument()
    expect(screen.getByText('1 approval gate')).toBeInTheDocument()

    const core = document.querySelector('.intelligence-core')
    expect(core).toHaveAttribute('data-state', 'working')
    expect(core).toHaveAttribute('data-engine', 'canvas-3d')
    expect(core).toHaveAttribute('data-interactive', 'true')

    const crewButtons = document.querySelectorAll('.eco-agent-node')
    expect(crewButtons).toHaveLength(10)
    expect(screen.getByAltText('Scout pixel specialist')).toHaveAttribute('src', '/sprites/crew/scout.webp')
    expect(screen.getByAltText('Nova pixel specialist')).toHaveAttribute('src', '/sprites/crew/nova.webp')

    const textarea = screen.getByLabelText('Describe your goal')
    fireEvent.change(textarea, { target: { value: 'Check deployment readiness' } })
    expect(document.querySelector('.intelligence-core')).toHaveAttribute('data-state', 'listening')
  })

  it('opens Agent Spotlight with acknowledgment and runs Ask Jarvis + profile navigation', () => {
    const store = makeStore()
    vi.mocked(useAppStore).mockReturnValue(store)

    render(
      <MemoryRouter>
        <Home />
      </MemoryRouter>,
    )

    const scoutBtn = screen.getByRole('button', { name: /Inspect Scout specialist/i })
    fireEvent.click(scoutBtn)

    const spotlight = screen.getByRole('region', { name: 'Scout ecosystem spotlight' })
    expect(within(spotlight).getByText('Audit FitCore API latency →')).toBeInTheDocument()

    fireEvent.click(within(spotlight).getByRole('button', { name: /Full Profile/i }))
    expect(store.selectAgent).toHaveBeenCalledWith('scout')

    fireEvent.click(within(spotlight).getByRole('button', { name: /Ask Jarvis/i }))
    expect(screen.getByRole('heading', { name: 'Status of Scout' })).toBeInTheDocument()
    expect(screen.getByText(/Audit FitCore API latency/)).toBeInTheDocument()
  })

  it('supports keyboard 3D rotation, zoom, and Reset view on the Jarvis core', () => {
    render(
      <MemoryRouter>
        <Home />
      </MemoryRouter>,
    )

    const interactiveWrap = document.querySelector('.jarvis-core-canvas-wrap.is-interactive') as HTMLElement
    expect(interactiveWrap).toBeInTheDocument()

    // Keyboard manipulation rotates camera & exposes Reset view
    fireEvent.keyDown(interactiveWrap, { key: 'ArrowRight' })
    fireEvent.keyDown(interactiveWrap, { key: '+' })
    expect(screen.getByRole('button', { name: /Reset Jarvis core orientation and zoom/i })).toBeInTheDocument()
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
    expect(screen.getByRole('button', { name: /Exit Immersive/i })).toBeInTheDocument()
    expect(document.querySelectorAll('.eco-agent-node')).toHaveLength(10)

    fireEvent.keyDown(window, { key: 'Escape' })
    expect(document.documentElement.dataset.homeImmersive).toBe('false')
    expect(document.querySelector('.chat-shell')).not.toHaveClass('chat-shell--immersive')
  })

  it('hides customization controls and reflects offline state honestly without inventing agents', () => {
    const partialAgents = makeStore().agents.slice(0, 5)
    vi.mocked(useAppStore).mockReturnValue(makeStore({ connection: 'offline', agents: partialAgents }))
    render(
      <MemoryRouter>
        <Home />
      </MemoryRouter>,
    )

    expect(screen.queryByRole('button', { name: /Customize/i })).not.toBeInTheDocument()
    expect(document.querySelector('.intelligence-core')).toHaveAttribute('data-state', 'offline')
    expect(document.querySelectorAll('.eco-agent-node')).toHaveLength(5)
  })
})
