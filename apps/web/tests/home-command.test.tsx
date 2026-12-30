import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import * as client from '../src/api/client'
import { Home } from '../src/pages/Home'
import { useResultsState } from '../src/state/useResultsState'
import { useAppStore } from '../src/state/AppStore'

vi.mock('../src/state/AppStore', () => ({ useAppStore: vi.fn() }))

function makeStore(overrides: Partial<ReturnType<typeof useAppStore>> = {}) {
  return {
    chat: {
      items: [], selected: null, busy: false, loading: false, error: '', historyError: '',
      refresh: vi.fn(), open: vi.fn(), clear: vi.fn(), send: vi.fn().mockResolvedValue(true),
    },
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

  it.each(['success', 'failure'])('manual_snapshot coalesces the slow state read and task discovery after %s', async outcome => {
    const store = makeStore()
    let finish!: () => void
    store.refresh = vi.fn((onFailure?: () => void) => new Promise<void>(resolve => {
      finish = () => {
        if (outcome === 'success') store.lastSync = '2026-12-01T00:00:15Z'
        else onFailure?.()
        resolve()
      }
    }))
    store.goals.selected = {
      id: 'goal-a', conversationId: 'conv-a', taskId: 'task-scout-1',
      title: 'Plan release', messages: [], planning: true,
    } as unknown as NonNullable<typeof store.goals.selected>
    const read = vi.spyOn(client, 'request').mockImplementation(async path =>
      path === '/api/results/operator' ? { actorId: 'reviewer' } : [],
    )
    function Page() {
      store.results = useResultsState()
      vi.mocked(useAppStore).mockReturnValue(store)
      return <Home />
    }
    const page = () => <MemoryRouter><Page /></MemoryRouter>
    try {
      const view = render(page())
      const reads = () => read.mock.calls.filter(([path]) => path.endsWith('/task-scout-1/executions'))
      await waitFor(() => expect(reads()).toHaveLength(1))
      await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Refresh saved work' })) })
      expect(store.refresh).toHaveBeenCalledTimes(1)
      await act(async () => { finish(); view.rerender(page()) })
      await waitFor(() => expect(reads()).toHaveLength(2))
      expect(read.mock.calls.filter(([path]) => path === '/api/results/operator')).toHaveLength(2)
    } finally { read.mockRestore() }
  })

  it('result_discovery reads the selected task once per reviewer refresh', async () => {
    const store = makeStore()
    store.goals.selected = {
      id: 'goal-a', conversationId: 'conv-a', taskId: 'task-scout-1',
      title: 'Plan release', messages: [], planning: true,
    } as unknown as NonNullable<typeof store.goals.selected>
    const read = vi.spyOn(client, 'request').mockImplementation(async path =>
      path === '/api/results/operator' ? { actorId: 'reviewer' } : [],
    )
    function Page() {
      store.results = useResultsState()
      vi.mocked(useAppStore).mockReturnValue(store)
      return <Home />
    }
    try {
      render(<MemoryRouter><Page /></MemoryRouter>)
      const reads = () => read.mock.calls.filter(([path]) => path.endsWith('/task-scout-1/executions'))
      await act(async () => { await store.results.refresh() })
      expect(reads()).toHaveLength(1)
      await act(async () => { await store.results.refresh() })
      expect(reads()).toHaveLength(2)
    } finally { read.mockRestore() }
  })

  it('renders living digital atmosphere with zero visible agent characters and reactive core state', () => {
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

    expect(document.querySelector('.home-atmosphere-canvas')).toBeInTheDocument()
    expect(document.querySelectorAll('.eco-agent-node')).toHaveLength(0)
    expect(document.querySelectorAll('.home-workforce-strip')).toHaveLength(0)
    expect(document.querySelectorAll('img[src*="/sprites/crew/"]')).toHaveLength(0)

    const textarea = screen.getByLabelText('Describe your goal')
    fireEvent.change(textarea, { target: { value: 'Check deployment readiness' } })
    expect(document.querySelector('.intelligence-core')).toHaveAttribute('data-state', 'listening')
  })

  it('saves an explicit research draft without model or network authority even when planning is enabled', async () => {
    const store = makeStore()
    store.goals.planning.policy = {
      enabled: true, maximumGoals: 3, admittedGoals: 0, expiresAt: '2099-01-01T00:00:00Z',
    } as NonNullable<typeof store.goals.planning.policy>
    vi.mocked(store.goals.submit).mockResolvedValue({ title: 'Cedar specifications' } as Awaited<ReturnType<typeof store.goals.submit>>)
    vi.mocked(useAppStore).mockReturnValue(store)
    render(<MemoryRouter><Home /></MemoryRouter>)
    fireEvent.click(screen.getByRole('combobox', { name: 'Request mode' }))
    fireEvent.click(screen.getByRole('option', { name: /Research draft/ }))
    fireEvent.change(screen.getByLabelText('Describe your goal'), { target: { value: 'What is the weight of Cedar?' } })
    expect(screen.getByText(/Web search and source retrieval are unavailable/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Save research draft' }))
    await waitFor(() => expect(store.goals.submit).toHaveBeenCalledWith('[Research request] What is the weight of Cedar?', false, undefined, undefined))
    expect(store.chat.send).not.toHaveBeenCalled()
  })

  it('uses dated, non-demo completions and never upgrades a status to a verified delivery', () => {
    const store = makeStore()
    const task = store.tasks[0]!
    const completed = { ...task, status: 'completed' as const, completedAt: '2026-12-29T01:00:00Z' }
    store.tasks = [
      { ...completed, id: 'task-completed', title: 'Seeded victory' },
      { ...task, id: 'task-demo-research', title: 'Simulator research' },
      { ...task, id: 'task-demo-artifacts', title: 'Simulator indexing' },
      { ...completed, id: 'undated', title: 'Missing time', completedAt: null },
      { ...completed, id: 'invalid', title: 'Broken time', completedAt: 'unknown' },
      { ...completed, id: 'older', title: 'First task' },
      { ...completed, id: 'newer', title: 'Latest task', completedAt: '2026-12-28T21:00:00-05:00' },
    ]
    store.approvals = [{ ...store.approvals[0]!, taskId: 'task-demo', title: 'Demo permission' }]
    vi.mocked(useAppStore).mockReturnValue(store)
    render(<MemoryRouter><Home /></MemoryRouter>)
    expect(screen.getByText('Latest recorded task completion')).toBeInTheDocument()
    expect(screen.queryByText(/Completed deliverable|Demo permission|Seeded victory/)).not.toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Describe your goal'), { target: { value: 'What tasks have you actually completed?' } })
    fireEvent.click(screen.getByRole('button', { name: 'Show answer' }))
    expect(screen.getByText('Completed tasks · 2')).toBeInTheDocument()
    expect(screen.getByText(/Completion times alone/)).toBeInTheDocument()
    const cards = Array.from(document.querySelectorAll('.workspace-answer button'))
    expect(cards.map(card => card.querySelector('time')?.dateTime)).toEqual([
      '2026-12-28T21:00:00-05:00', '2026-12-29T01:00:00Z',
    ])
    expect(cards[0]).toHaveTextContent('Latest task')
    expect(cards[1]).toHaveTextContent('First task')
    expect(store.chat.send).not.toHaveBeenCalled()
    expect(store.goals.submit).not.toHaveBeenCalled()
  })

  it.each([
    'Improve task-level retries',
    'Create risk-based review',
    'Fix disk-space monitoring',
    'Explain basic algebra',
    'Add basic CRUD endpoints',
    'Document Basic SQL queries',
    'Implement basic CI checks',
    'Add basic HTTP health checks',
    'Add basic jobs queue',
    'Support basic internationalization',
    'Expand Slovakia regional pilot',
    'Summarize boroughs_2026 metrics',
    'Track weighs_tonnes schema',
    'Migrate logsk_events table',
    'Audit non-sk-route fallback',
  ])('retains ordinary task titles for %s', title => {
    const store = makeStore()
    store.tasks = [{ ...store.tasks[0]!, title, status: 'completed', completedAt: '2026-12-29T01:00:00Z' }]
    store.approvals = []
    vi.mocked(useAppStore).mockReturnValue(store)
    render(<MemoryRouter><Home /></MemoryRouter>)
    expect(screen.getByText(title)).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Describe your goal'), { target: { value: 'What tasks have you actually completed?' } })
    fireEvent.click(screen.getByRole('button', { name: 'Show answer' }))
    expect(document.querySelector('.workspace-answer')).toHaveTextContent(title)
    fireEvent.change(screen.getByLabelText('Describe your goal'), { target: { value: `Status of ${title.split(' ')[2]}` } })
    fireEvent.click(screen.getByRole('button', { name: 'Show answer' }))
    expect(document.querySelector('.workspace-answer')).toHaveTextContent('Matching tasks · 1')
    expect(document.querySelector('.workspace-answer')).toHaveTextContent(title)
  })

  it.each([
    'Replace sk-EXAMPLE',
    'OPENAI_KEY=sk-EXAMPLE',
    'Rotate ghp_EXAMPLE',
    'Rotate github_pat_EXAMPLE',
    'Revoke AKIAIOSFODNN7EXAMPLE',
    'Revoke AIzaSyEXAMPLE',
    'Revoke gsk_EXAMPLE',
    'API key: EXAMPLE',
    'private_key=EXAMPLE',
    'Authorization: Basic EXAMPLE',
    'Header Basic YWxpY2U6ZXhhbXBsZQ==',
    'Header Basic dTpw',
    'Header Basic w7w6cA==',
  ])('withholds sensitive task labels on Home and in answers for %s', title => {
    const store = makeStore()
    store.tasks = [{ ...store.tasks[0]!, title, status: 'completed', completedAt: '2026-12-29T01:00:00Z' }]
    store.approvals = []
    vi.mocked(useAppStore).mockReturnValue(store)
    render(<MemoryRouter><Home /></MemoryRouter>)
    expect(screen.getByText('Latest recorded task completion')).toBeInTheDocument()
    expect(document.body).not.toHaveTextContent('EXAMPLE')
    expect(document.body).not.toHaveTextContent('YWxpY2U6ZXhhbXBsZQ==')
    expect(document.body).not.toHaveTextContent('dTpw')
    expect(document.body).not.toHaveTextContent('w7w6cA==')
    fireEvent.change(screen.getByLabelText('Describe your goal'), { target: { value: 'What tasks have you actually completed?' } })
    fireEvent.click(screen.getByRole('button', { name: 'Show answer' }))
    expect(document.querySelector('.workspace-answer')).toHaveTextContent('[title withheld]')
    expect(document.body).not.toHaveTextContent('EXAMPLE')
    fireEvent.change(screen.getByLabelText('Describe your goal'), { target: { value: 'Status of example' } })
    fireEvent.click(screen.getByRole('button', { name: 'Show answer' }))
    expect(document.querySelector('.workspace-answer')).toHaveTextContent('Matching tasks · 0')
    expect(document.body).not.toHaveTextContent('EXAMPLE')
  })

  it.each(['What deliverables are ready?', 'Status of report'])('masks copied task titles in the result listing for %s', text => {
    const store = makeStore()
    store.results.actorId = 'reviewer'
    store.results.artifacts = [{ id: 'report', taskId: 'task-scout-1', name: 'Report github_pat_EXAMPLE', summary: 'password: EXAMPLE' }] as typeof store.results.artifacts
    vi.mocked(useAppStore).mockReturnValue(store)
    render(<MemoryRouter><Home /></MemoryRouter>)
    fireEvent.change(screen.getByLabelText('Describe your goal'), { target: { value: text } })
    fireEvent.click(screen.getByRole('button', { name: 'Show answer' }))
    expect(document.querySelector('.workspace-answer')).toHaveTextContent('[title withheld]')
    expect(document.body).not.toHaveTextContent('EXAMPLE')
  })

  it.each([
    ['missing', 'Unavailable'],
    ['denied', 'Unavailable'],
    ['loading', 'Loading'],
    ['empty', '0'],
  ])('distinguishes %s accepted deliverables from an observed zero', (status, label) => {
    const store = makeStore()
    store.results.actorId = status === 'missing' ? null : 'reviewer'
    store.results.loading = status === 'loading'
    store.results.error = status === 'denied' ? 'Access denied' : ''
    vi.mocked(useAppStore).mockReturnValue(store)
    render(<MemoryRouter><Home /></MemoryRouter>)
    fireEvent.change(screen.getByLabelText('Describe your goal'), { target: { value: 'What deliverables are ready?' } })
    fireEvent.click(screen.getByRole('button', { name: 'Show answer' }))
    expect(screen.getByText(`Accepted deliverables · ${label}`)).toBeInTheDocument()
    if (status === 'empty') expect(screen.getByText(/up to 100/i)).toBeInTheDocument()
  })

  it.each([
    ['What tasks failed?', 'Failed tasks · 1'],
    ['What are the current blockers?', 'Tasks blocked by dependencies · 1'],
    ['What needs my attention?', 'Pending approvals · 1 · Output reviews · 1'],
  ])('includes the relevant saved work for %s', (text, expected) => {
    const store = makeStore()
    const task = store.tasks[0]!
    store.tasks = [
      task,
      { ...task, status: 'failed', id: 'broken' },
      { ...task, status: 'waiting', id: 'dependent', blockedBy: ['broken'] },
      { ...task, status: 'cancelled', id: 'dropped', blockedBy: ['broken'] },
    ]
    store.results.actorId = 'reviewer'
    store.results.items = [{ execution: { taskId: task.id }, taskTitle: 'Draft ready' }] as typeof store.results.items
    vi.mocked(useAppStore).mockReturnValue(store)
    render(<MemoryRouter><Home /></MemoryRouter>)
    fireEvent.change(screen.getByLabelText('Describe your goal'), { target: { value: text } })
    fireEvent.click(screen.getByRole('button', { name: 'Show answer' }))
    expect(document.querySelector('.workspace-answer')).toHaveTextContent(expected)
    if (text === 'What needs my attention?') {
      expect(document.querySelector('.workspace-answer')).toHaveTextContent('Failed tasks · 1 · Waiting on dependencies · 1')
    }
    expect(store.chat.send).not.toHaveBeenCalled()
    expect(store.goals.submit).not.toHaveBeenCalled()
  })

  it('keeps the Home and briefing counts in agreement for assigned, retrying and queued tasks', () => {
    const store = makeStore()
    const task = store.tasks[0]!
    store.tasks = [
      { ...task, id: 'retry', status: 'retrying' },
      { ...task, id: 'assigned', status: 'assigned' },
      { ...task, id: 'saved', status: 'queued' },
      { ...task, id: 'task-demo', status: 'assigned' },
      { ...task, id: 'task-failed', status: 'failed' },
      { ...task, id: 'task-queued', status: 'queued' },
    ]
    store.approvals = []
    vi.mocked(useAppStore).mockReturnValue(store)
    render(<MemoryRouter><Home /></MemoryRouter>)
    expect(screen.getByText('2 active task records')).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Describe your goal'), { target: { value: 'Workspace summary' } })
    fireEvent.click(screen.getByRole('button', { name: 'Show answer' }))
    expect(screen.getByText(/0 completed · 2 active · 1 queued · 0 pending approvals · 0 blocked/)).toBeInTheDocument()
    expect(screen.getByText(/exclude built-in demos/)).toBeInTheDocument()
  })

  it('supports keyboard 3D rotation and zoom without exposing any Reset View control', () => {
    render(
      <MemoryRouter>
        <Home />
      </MemoryRouter>,
    )

    const core = document.querySelector('.intelligence-core') as HTMLElement
    const interactiveWrap = document.querySelector('.jarvis-core-canvas-wrap.is-interactive') as HTMLElement
    expect(interactiveWrap).toBeInTheDocument()

    fireEvent.keyDown(interactiveWrap, { key: 'ArrowRight' })
    fireEvent.keyDown(interactiveWrap, { key: 'ArrowUp' })
    fireEvent.keyDown(interactiveWrap, { key: '+' })

    expect(Number(core.getAttribute('data-yaw'))).not.toBe(0)
    expect(Number(core.getAttribute('data-pitch'))).not.toBe(0)
    expect(screen.queryByRole('button', { name: /Reset/i })).not.toBeInTheDocument()
    expect(document.querySelector('.jarvis-core-reset-btn')).not.toBeInTheDocument()
  })

  it('toggles Full-Screen Immersive Companion Mode cleanly with zero visible agents and exits on Escape', () => {
    render(
      <MemoryRouter>
        <Home />
      </MemoryRouter>,
    )

    const immersiveBtn = screen.getByRole('button', { name: 'Immersive' })
    fireEvent.click(immersiveBtn)
    expect(document.documentElement.dataset.homeImmersive).toBe('true')
    expect(document.querySelector('.chat-shell')).toHaveClass('chat-shell--immersive')
    expect(document.querySelector('.home-atmosphere-wrap')).toHaveAttribute('data-mode', 'immersive')
    expect(screen.getByRole('button', { name: /Exit Immersive/i })).toBeInTheDocument()
    expect(document.querySelectorAll('.eco-agent-node')).toHaveLength(0)
    expect(document.querySelectorAll('img[src*="/sprites/crew/"]')).toHaveLength(0)

    fireEvent.keyDown(window, { key: 'Escape' })
    expect(document.documentElement.dataset.homeImmersive).toBe('false')
    expect(document.querySelector('.chat-shell')).not.toHaveClass('chat-shell--immersive')
  })

  it('hides customization controls, preserves quick workspace lookup, and reflects offline state honestly', () => {
    vi.mocked(useAppStore).mockReturnValue(makeStore({ connection: 'offline' }))
    render(
      <MemoryRouter>
        <Home />
      </MemoryRouter>,
    )

    expect(screen.queryByRole('button', { name: /Customize/i })).not.toBeInTheDocument()
    expect(document.querySelector('.intelligence-core')).toHaveAttribute('data-state', 'offline')

    fireEvent.click(screen.getByRole('button', { name: /What’s running/i }))
    expect(screen.getByRole('heading', { name: 'What’s running?' })).toBeInTheDocument()
    expect(screen.getByText(/Audit FitCore API latency/)).toBeInTheDocument()
  })

  it('sends a greeting in Automatic without creating a goal or invoking steering', async () => {
    const store = makeStore()
    vi.mocked(useAppStore).mockReturnValue(store)
    render(<MemoryRouter><Home /></MemoryRouter>)
    const composer = screen.getByLabelText('Describe your goal')
    fireEvent.change(composer, { target: { value: 'Hello, JARVIS.' } })
    expect(screen.queryByText('Mode needed')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Send message' }))
    await waitFor(() => expect(store.chat.send).toHaveBeenCalledWith('Hello, JARVIS.'))
    expect(store.goals.submit).not.toHaveBeenCalled()
    expect(store.action).not.toHaveBeenCalled()
  })

  it('never labels a pending hosted reply as a local conversation', () => {
    const store = makeStore()
    store.chat = { ...store.chat, busy: true, sendingHosted: true }
    vi.mocked(useAppStore).mockReturnValue(store)
    render(<MemoryRouter><Home /></MemoryRouter>)
    expect(screen.getByText(/Waiting for the hosted reply/)).toBeInTheDocument()
    expect(screen.queryByText(/Local conversation/)).not.toBeInTheDocument()
    expect(screen.getByText(/Hosted conversation · One message only/)).toBeInTheDocument()
    expect(screen.getByText('Hosted message')).toBeInTheDocument()
    expect(screen.queryByText(/Local \/ draft|Router paused/)).not.toBeInTheDocument()
    expect(screen.getByRole('combobox', { name: 'Request mode' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Attach text or code file' })).toBeDisabled()
    expect(document.querySelector('#goal-form input[type=file]')).toBeDisabled()
  })

  it('blocks alternate submissions during a pending chat even if the active context changes', () => {
    const store = makeStore()
    vi.mocked(useAppStore).mockReturnValue(store)
    const page = () => <MemoryRouter><Home /></MemoryRouter>
    const view = render(page())
    const composer = screen.getByLabelText('Describe your goal') as HTMLTextAreaElement
    fireEvent.change(composer, { target: { value: 'Create a task to document the release checklist' } })
    store.chat = { ...store.chat, busy: true, sendingHosted: true }
    view.rerender(page())
    const form = composer.form
    if (!form) throw new Error('Missing composer form')
    const submit = vi.spyOn(form, 'requestSubmit')
    try {
      fireEvent.keyDown(composer, { key: 'Enter' })
      fireEvent.submit(form)
      expect(submit).not.toHaveBeenCalled()
      expect(store.goals.submit).not.toHaveBeenCalled()
      expect(store.chat.send).not.toHaveBeenCalled()
      expect(store.action).not.toHaveBeenCalled()
    } finally {
      submit.mockRestore()
    }
  })

  it('offers only the exact checked hosted model and requires a separate click for this text', async () => {
    const store = makeStore()
    store.runtime = { ...store.runtime, actorId: 'operator' }
    vi.mocked(useAppStore).mockReturnValue(store)
    const preview = vi.spyOn(client, 'request').mockResolvedValue({ provider: 'screened', integration: 'groq', model: 'exact' })
    try {
      render(<MemoryRouter><Home /></MemoryRouter>)
      const composer = screen.getByLabelText('Describe your goal')
      fireEvent.change(composer, { target: { value: 'Why is the sky blue?' } })
      const check = () => fireEvent.click(screen.getByRole('button', { name: 'Check hosted option' }))
      const send = () => screen.findByRole('button', { name: 'Send only this message to groq / exact' })
      expect(preview).not.toHaveBeenCalled()
      check()
      await send()
      expect(preview).toHaveBeenCalledWith('/api/conversations/qualified-route', {
        cache: 'no-store', redirect: 'error', headers: { 'X-Jarvis-Actor-Id': 'operator' },
      })
      expect(store.chat.send).not.toHaveBeenCalled()
      expect(screen.getByText(/no history or attachments/i)).toBeInTheDocument()
      fireEvent.change(composer, { target: { value: 'How do clouds form?' } })
      expect(screen.queryByRole('button', { name: /send only this message/i })).not.toBeInTheDocument()
      check()
      fireEvent.click(await send())
      await waitFor(() => expect(store.chat.send).toHaveBeenCalledWith('How do clouds form?', {
        provider: 'screened', integration: 'groq', model: 'exact', actorId: 'operator',
      }))
      expect(store.chat.send).toHaveBeenCalledTimes(1)
      expect(store.goals.submit).not.toHaveBeenCalled()
    } finally {
      preview.mockRestore()
    }
  })

  it('keeps workspace questions local and holds hosted selection without a model operator', () => {
    render(<MemoryRouter><Home /></MemoryRouter>)
    const composer = screen.getByLabelText('Describe your goal')
    fireEvent.change(composer, { target: { value: 'What are you working on?' } })
    expect(screen.queryByRole('button', { name: 'Check hosted option' })).not.toBeInTheDocument()
    fireEvent.change(composer, { target: { value: 'Why is the sky blue?' } })
    fireEvent.click(screen.getByRole('button', { name: 'Check hosted option' }))
    expect(screen.getByText(/select a local model operator/i)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Send message' })).toBeEnabled()
  })

  it('shows a saved reply and sends a contextual follow-up to that thread', async () => {
    const store = makeStore()
    store.chat.selected = {
      id: 'chat-fixture', title: 'First chat', updatedAt: '2026-12-24T00:00:00Z',
      completedTurns: 1, historyTruncated: false,
      turns: [{id: 'turn', text: 'What is queued?', reply: 'A release review is queued.',
        model: 'fixture:local', observedAt: '2026-12-24T00:00:00Z'}],
    }
    vi.mocked(useAppStore).mockReturnValue(store)
    render(<MemoryRouter><Home /></MemoryRouter>)
    expect(screen.getByRole('article', { name: 'Jarvis reply' })).toHaveTextContent('A release review is queued.')
    fireEvent.change(screen.getByLabelText('Describe your goal'), { target: { value: 'What is it about?' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send message' }))
    await waitFor(() => expect(store.chat.send).toHaveBeenCalledWith('What is it about?'))
    expect(store.goals.submit).not.toHaveBeenCalled()
  })

  it('keeps accepted-work drafts and an in-flight answer across workspace refreshes', async () => {
    const store = makeStore()
    const task = store.tasks[0]!
    const thread = { id: 'chat-first', title: 'First chat', updatedAt: '2026-12-29T00:00:00Z', completedTurns: 0, historyTruncated: false, turns: [] }
    store.chat.selected = thread
    const references = [{
      artifactId: 'saved-result', sourceTaskId: task.id, reviewId: 'review',
      executionId: 'execution', resultHash: 'a'.repeat(64),
    }]
    const selection = { projectId: task.projectId, references }
    let finishRefresh: ((value: unknown) => void) | undefined
    let finishAnswer: ((value: unknown) => void) | undefined
    let answerSignal: AbortSignal | null | undefined
    let refreshPending = false
    const read = vi.spyOn(client, 'request').mockImplementation(async (path, init) => {
      if (path === '/api/results/operator') {
        if (refreshPending) return new Promise(resolve => { finishRefresh = resolve })
        return { actorId: 'reviewer' }
      }
      if (path === '/api/results/artifacts') return [
        { id: 'saved-result', taskId: task.id, name: 'Saved checklist' },
        { id: 'draft-result', taskId: task.id, name: 'Draft selection' },
      ]
      if (path.endsWith('/answer')) {
        answerSignal = init?.signal
        return new Promise(resolve => { finishAnswer = resolve })
      }
      if (path.endsWith('/accepted-work')) return path.includes('chat-first')
        ? selection : { ...selection, references: [] }
      return []
    })
    function Page() {
      store.results = useResultsState()
      vi.mocked(useAppStore).mockReturnValue(store)
      return <Home />
    }
    const page = () => <MemoryRouter><Page /></MemoryRouter>
    try {
      const view = render(page())
      fireEvent.click(await screen.findByRole('button', { name: 'Accepted work' }))
      const question = await screen.findByLabelText('Question about selected work')
      const draft = screen.getByRole<HTMLOptionElement>('option', { name: 'Draft selection' })
      draft.selected = true
      fireEvent.change(screen.getByRole('listbox'))
      fireEvent.change(question, { target: { value: 'Summarize the saved checklist' } })
      fireEvent.click(screen.getByRole('button', { name: 'Ask about saved selection' }))

      refreshPending = true
      store.syncRevision = 1
      view.rerender(page())
      await waitFor(() => expect(finishRefresh).toBeDefined())
      expect(screen.getByRole('dialog', { name: 'Accepted work' })).toBeInTheDocument()
      expect(answerSignal?.aborted).toBe(false)
      refreshPending = false
      await act(async () => { finishRefresh?.({ actorId: 'reviewer' }) })
      await act(async () => { finishAnswer?.({ reply: 'Private checklist answer', model: 'fixture:local', references }) })
      expect(await screen.findByText('Private checklist answer')).toBeVisible()
      expect(screen.getByLabelText('Question about selected work')).toHaveValue('Summarize the saved checklist')
      expect(screen.getByRole<HTMLOptionElement>('option', { name: 'Draft selection' }).selected).toBe(true)
      expect(store.chat.send).not.toHaveBeenCalled()

      store.chat.selected = { ...thread, id: 'chat-second', title: 'Second chat' }
      view.rerender(page())
      expect(screen.queryByRole('dialog', { name: 'Accepted work' })).not.toBeInTheDocument()
      fireEvent.click(screen.getByRole('button', { name: 'Accepted work' }))
      await screen.findByRole('option', { name: 'Saved checklist' })
      expect(screen.queryByText('Private checklist answer')).not.toBeInTheDocument()
      expect(screen.queryByLabelText('Question about selected work')).not.toBeInTheDocument()
      expect(read.mock.calls.some(([path]) => path.includes('/chat-second/accepted-work'))).toBe(true)
    } finally { read.mockRestore() }
  })

  it.each([
    ['What failed?', /^Failed tasks/],
    ['Show me projects', /^Projects ·/],
    ['What deliverables are ready?', /^Accepted deliverables ·/],
    ['Show me completed tasks', /^Completed tasks/],
  ])('answers %s from workspace state within a saved chat', (question, heading) => {
    const store = makeStore()
    store.chat.selected = {
      id: 'chat-fixture', title: 'First chat', updatedAt: '2026-12-24T00:00:00Z',
      completedTurns: 1, historyTruncated: false,
      turns: [{ id: 'turn', text: 'Hello', reply: 'Hi there.',
        model: 'fixture:local', observedAt: '2026-12-24T00:00:00Z' }],
    }
    vi.mocked(useAppStore).mockReturnValue(store)
    render(<MemoryRouter><Home /></MemoryRouter>)

    fireEvent.change(screen.getByLabelText('Describe your goal'), { target: { value: question } })
    fireEvent.click(screen.getByRole('button', { name: 'Show answer' }))

    expect(screen.getByRole('heading', { name: question })).toBeInTheDocument()
    expect(screen.getByText(heading)).toBeInTheDocument()
    expect(screen.getByRole('article', { name: 'Jarvis reply' })).toHaveTextContent('Hi there.')
    expect(store.chat.send).not.toHaveBeenCalled()
    expect(store.chat.clear).not.toHaveBeenCalled()
    expect(store.goals.submit).not.toHaveBeenCalled()
  })

  it('keeps an explicit Automatic draft on the draft intake path', async () => {
    const store = makeStore()
    store.goals.planning.policy = {
      enabled: true, expiresAt: '2099-01-01T00:00:00Z', admittedGoals: 0, maximumGoals: 2,
    } as NonNullable<typeof store.goals.planning.policy>
    const text = 'Preserve this draft without planning or execution.'
    vi.mocked(useAppStore).mockReturnValue(store)
    render(<MemoryRouter><Home /></MemoryRouter>)
    fireEvent.change(screen.getByLabelText('Describe your goal'), { target: { value: text } })
    fireEvent.click(screen.getByRole('button', { name: 'Save goal' }))
    await waitFor(() => expect(store.goals.submit).toHaveBeenCalledWith(text, false, undefined, undefined))
    expect(store.chat.send).not.toHaveBeenCalled()
  })

})
