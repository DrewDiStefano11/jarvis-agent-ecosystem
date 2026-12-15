import { projectGroups } from '../state/projects'
import { projectTitle } from '../state/projectVisual'
import { workspaceQuestion } from '../state/workspaceQuestions'
import { AgentAvatar } from './AgentAvatar'
import { WorkspaceAnswer } from './WorkspaceAnswer'
import { useEffect, useRef, useState } from 'react'
import { GoalComposer } from './GoalComposer'
import { useNavigate, useLocation } from 'react-router-dom'
import { useAppStore } from '../state/AppStore'
import { TaskCreateForm } from './TaskCreateForm'
import { NavIcon } from './NavIcon'
import '../styles/command.css'

type Icon = 'search' | 'identity' | 'task' | 'agent' | 'approval' | 'page' | 'memory' | 'close' | 'next'
function CommandIcon({ kind }: { kind: Icon }) {
  const iconName =
    kind === 'identity' ? 'agents'
      : kind === 'task' ? 'tasks'
      : kind === 'agent' ? 'agents'
      : kind === 'approval' ? 'approvals'
      : kind === 'memory' ? 'memory'
      : kind === 'page' ? 'file'
      : kind
  return <NavIcon name={iconName} />
}

const pages = [
  ['/', 'Home', 'Conversations and goals'],
  ['/projects', 'Projects', 'Project workspaces and roadmaps'],
  ['/tasks', 'Tasks', 'Goals, Kanban, and task records'],
  ['/inbox', 'Inbox', 'Daily briefing and review queue'],
  ['/approvals', 'Approvals', 'Approval inbox'],
  ['/agents', 'Agents', 'Registered workforce and simulated agents'],
  ['/memory', 'Memory', 'Interactive knowledge graph and provenance'],
  ['/library', 'Library', 'Accepted outputs and artifacts'],
  ['/audit', 'Activity', 'Evolution and audit trail'],
  ['/analytics', 'Analytics', 'Throughput, activity metrics, and quotas'],
  ['/lab', 'Business Lab', 'Ventures and experiments'],
  ['/mission-control', 'Overview', 'Mission Control dashboard'],
  ['/models', 'AI providers', 'Model resources and quotas'],
  ['/system', 'System', 'Health and system controls'],
  ['/runtime', 'Planning', 'Local planning and authorized runtime evidence'],
  ['/evolution', 'Evolution', 'Roadmap tracks and self-improvement backlog'],
  ['/settings', 'Settings', 'Preferences, density, and diagnostics'],
  ['/office', 'Office', 'Visual office'],
] as const

const routeContextLabels: Record<string, string> = {
  '/projects': 'Projects Studio',
  '/tasks': 'Tasks Index',
  '/inbox': 'Review Inbox',
  '/approvals': 'Approval Queue',
  '/agents': 'Workforce & Agents',
  '/memory': 'Memory Constellation',
  '/library': 'Deliverables Library',
  '/audit': 'Activity Stream',
  '/analytics': 'Analytics',
  '/lab': 'Business Lab',
  '/mission-control': 'Overview',
  '/models': 'AI Providers',
  '/system': 'System Health',
  '/runtime': 'Planning Workspace',
  '/evolution': 'Evolution',
  '/settings': 'Settings',
}

interface AskContextDetail {
  prompt?: string
  projectId?: string
  contextLabel?: string
}

type Result = { id: string; title: string; evidence: string; destination: string; icon: Icon; search: string; open: () => void }

export function JarvisCommand() {
  const store = useAppStore()
  const navigate = useNavigate()
  const dialog = useRef<HTMLDialogElement>(null)
  const searchInput = useRef<HTMLInputElement>(null)
  const [open, setOpen] = useState(false)
  const [engaged, setEngaged] = useState(false)
  const [mode, setMode] = useState('find')
  const [query, setQuery] = useState('')
  const [created, setCreated] = useState<{ id: string; title: string; warning: string } | null>(null)
  const [formGeneration, setFormGeneration] = useState(0)
  const [refreshing, setRefreshing] = useState(false)
  const [askContext, setAskContext] = useState<AskContextDetail | null>(null)
  const location = useLocation()
  const urlParams = new URLSearchParams(location.search)
  const project =
    location.pathname === '/projects'
      ? (urlParams.get('id') ?? projectGroups(store.tasks).keys().next().value)
      : location.pathname === '/lab'
        ? 'business-lab'
        : location.pathname === '/tasks'
          ? (urlParams.get('project') || null)
          : null
  const derivedContextLabel =
    project && location.pathname === '/projects'
      ? `Project · ${projectTitle(project)}`
      : (routeContextLabels[location.pathname] ?? 'Jarvis Workspace')
  const refreshGoals = store.goals?.items.length ? undefined : store.goals?.refresh
  const { loadIdentities } = store.runtime
  const stale = !import.meta.env.VITE_SHOWCASE && Boolean(store.error || store.resyncRequired || !store.system || store.connection !== 'connected')
  const close = () => {
    dialog.current?.close()
    setOpen(false)
    setAskContext(null)
    if (mode === 'ask') setMode('find')
  }

  useEffect(() => {
    if (open) {
      dialog.current?.showModal()
      if (mode === 'ask') {
        requestAnimationFrame(() => dialog.current?.querySelector('textarea')?.focus())
      } else {
        searchInput.current?.focus()
      }
      void loadIdentities?.().catch(() => { /* Shared identity state exposes the error and preserves last-known data. */ })
    } else if (dialog.current?.open) {
      dialog.current.close()
    }
  }, [open, mode, loadIdentities])

  useEffect(() => { if (open) void refreshGoals?.() }, [open, refreshGoals])

  useEffect(() => {
    const onAskEvent = (event: Event) => {
      const otherDialog = document.querySelector('[aria-modal="true"]:not(.jarvis-command-dialog), dialog[open]:not(.jarvis-command-dialog)')
      if (store.selectedTaskId || store.selectedAgentId || otherDialog) return
      const detail = (event as CustomEvent<AskContextDetail | undefined>).detail
      setAskContext(detail ?? null)
      setEngaged(true)
      setMode('ask')
      setOpen(true)
    }
    window.addEventListener('jarvis:ask', onAskEvent)
    return () => window.removeEventListener('jarvis:ask', onAskEvent)
  }, [store.selectedTaskId, store.selectedAgentId])

  useEffect(() => {
    const shortcut = (event: KeyboardEvent) => {
      if (!(event.ctrlKey || event.metaKey) || event.key.toLowerCase() !== 'k' || event.altKey || event.repeat || event.isComposing) return
      const otherDialog = document.querySelector('[aria-modal="true"]:not(.jarvis-command-dialog), dialog[open]:not(.jarvis-command-dialog)')
      if (store.selectedTaskId || store.selectedAgentId || otherDialog) return
      event.preventDefault()
      setEngaged(true)
      setOpen(current => !current)
    }
    window.addEventListener('keydown', shortcut)
    return () => window.removeEventListener('keydown', shortcut)
  }, [store.selectedTaskId, store.selectedAgentId])

  const visit = (path: string) => { close(); navigate(path) }
  const groups: { name: string; items: Result[] }[] = [
    {
      name: 'Registered identities',
      items: store.runtime.identities.map(identity => ({
        id: identity.id,
        title: identity.display_name,
        evidence: `${identity.lifecycle_state} · registered identity`,
        destination: identity.lifecycle_state === 'active' && identity.is_enabled ? 'Open in Planning' : 'Open workforce',
        icon: 'identity',
        search: [identity.display_name, identity.id, identity.stable_key, identity.description, identity.lifecycle_state].join(' '),
        open: () => {
          if (identity.lifecycle_state === 'active' && identity.is_enabled) {
            store.runtime.selectActor(identity.id)
            visit('/runtime')
          } else {
            visit('/agents')
          }
        },
      })),
    },
    {
      name: 'Projects',
      items: [...new Set(store.tasks.map(task => task.projectId).filter((id): id is string => Boolean(id)))].map(id => ({
        id,
        title: id,
        evidence: 'Project ID',
        destination: 'Open project',
        icon: 'page',
        search: id,
        open: () => { setOpen(false); navigate('/projects?id=' + encodeURIComponent(id)) },
      })),
    },
    {
      name: 'Recent conversations',
      items: (store.goals?.items ?? []).map(goal => ({
        id: goal.id,
        title: goal.title,
        evidence: new Date(goal.createdAt).toLocaleDateString(),
        destination: 'Open conversation',
        icon: 'page',
        search: [goal.title, ...goal.messages.map(message => message.content)].join(' '),
        open: () => { void store.goals.open(goal.id); visit('/'); window.scrollTo(0, 0) },
      })),
    },
    {
      name: 'Task records',
      items: store.tasks.map(task => ({
        id: task.id,
        title: task.title,
        evidence: `${task.status.replaceAll('_', ' ')} · task record`,
        destination: 'Inspect task',
        icon: 'task',
        search: [task.id, task.title, task.request, task.result ?? '', task.statusMessage, task.parentTaskId ?? ''].join(' '),
        open: () => { close(); store.selectTask(task.id) },
      })),
    },
    {
      name: 'Simulated agents',
      items: store.agents.map(agent => ({
        id: agent.id,
        title: agent.name,
        evidence: `${agent.status} · simulated agent`,
        destination: 'Inspect simulated agent',
        icon: 'agent',
        search: [agent.id, agent.name, agent.role, ...agent.capabilities].join(' '),
        open: () => { close(); store.selectAgent(agent.id) },
      })),
    },
    {
      name: 'Approvals',
      items: store.approvals.map(approval => ({
        id: approval.id,
        title: approval.title,
        evidence: `${approval.status} · approval record`,
        destination: 'Open approval inbox',
        icon: 'approval',
        search: [approval.id, approval.title, approval.taskId, approval.description, approval.status].join(' '),
        open: () => visit('/approvals?id=' + encodeURIComponent(approval.id)),
      })),
    },
    {
      name: 'Verified deliverables',
      items: (store.results?.artifacts ?? []).map(item => ({
        id: item.id,
        title: item.name,
        evidence: `${item.summary} · accepted artifact`,
        destination: 'Open in Library',
        icon: 'page',
        search: [item.id, item.name, item.summary, item.taskId, item.resultHash].join(' '),
        open: () => visit('/library?artifact=' + encodeURIComponent(item.id)),
      })),
    },
    {
      name: 'Pages',
      items: pages.map(([path, title, description]) => ({
        id: path,
        title,
        evidence: description,
        destination: 'Open page',
        icon: path === '/memory' ? 'memory' : 'page',
        search: `${title} ${description}`,
        open: () => visit(path),
      })),
    },
  ]

  const question = workspaceQuestion(query)
  const needle = query.trim().toLowerCase()
  const matched = groups.map(group => ({ ...group, items: group.items.filter(item => item.search.toLowerCase().includes(needle)) }))
  const count = matched.reduce((sum, group) => sum + group.items.length, 0)
  const shown = matched.reduce((sum, group) => sum + Math.min(8, group.items.length), 0)
  const disabledLauncher = Boolean(store.selectedAgentId || store.selectedTaskId)

  return (
    <>
      <button
        className="jarvis-command-launcher"
        aria-label="Search Jarvis"
        aria-haspopup="dialog"
        aria-expanded={open}
        onClick={() => { setEngaged(true); setOpen(true) }}
        disabled={disabledLauncher}
      >
        <CommandIcon kind="search" />
        <span>Search records or ask about work…</span>
        <kbd>Ctrl K</kbd>
      </button>

      {location.pathname !== '/' && !open && (
        <button
          type="button"
          className="jarvis-floating-ask"
          aria-label="Open conversational command"
          disabled={disabledLauncher}
          onClick={() => { setAskContext(null); setEngaged(true); setMode('ask'); setOpen(true) }}
        >
          <NavIcon name="sparkles" />
          <span>Ask Jarvis</span>
          <kbd>Ctrl K</kbd>
        </button>
      )}

      <dialog
        ref={dialog}
        className="jarvis-command-dialog"
        aria-labelledby="jarvis-command-title"
        aria-modal="true"
        onCancel={event => { event.preventDefault(); close() }}
        onClose={() => { if (!dialog.current?.open) { setOpen(false); setMode(current => current === 'ask' ? 'find' : current) } }}
        onKeyDown={event => {
          if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); close(); return }
          if (event.key !== 'Tab') return
          const controls = Array.from(event.currentTarget.querySelectorAll<HTMLElement>('button:enabled,input:enabled,select:enabled,textarea:enabled,a[href],[tabindex]:not([tabindex="-1"])'))
            .filter(element => !element.closest('[hidden]'))
            .sort((a, b) => a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1)
          const first = controls[0]
          const last = controls.at(-1)
          if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus() }
          else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus() }
        }}
      >
        {engaged && (
          <>
            <header>
              <h2 id="jarvis-command-title">Search Jarvis</h2>
              <button aria-label="Close Search Jarvis" onClick={close}><CommandIcon kind="close" /></button>
            </header>
            <div className="jarvis-command-modes" role="group" aria-label="Command mode">
              <button aria-pressed={mode === 'find'} onClick={() => { setMode('find'); requestAnimationFrame(() => searchInput.current?.focus()) }}>
                Find records
              </button>
              {location.pathname !== '/' && (
                <button
                  aria-pressed={mode === 'ask'}
                  onClick={() => {
                    setMode('ask')
                    requestAnimationFrame(() => dialog.current?.querySelector('textarea')?.focus())
                  }}
                >
                  Ask Jarvis
                </button>
              )}
              <button disabled={Boolean(import.meta.env.VITE_SHOWCASE)} aria-pressed={mode === 'create'} onClick={() => setMode('create')}>
                New task request
              </button>
            </div>
            {stale && (
              <button
                disabled={refreshing}
                onClick={async () => { setRefreshing(true); try { await store.refresh() } finally { setRefreshing(false) } }}
              >
                {refreshing ? 'Refreshing…' : 'Refresh state'}
              </button>
            )}
            {open && mode === 'ask' && location.pathname !== '/' && (
              <GoalComposer
                key={`${location.key}:${askContext?.prompt ?? ''}`}
                initialProject={
                  askContext?.projectId
                  ?? (project && (project === 'business-lab' || store.tasks.some(task => task.projectId === project)) ? project : '')
                }
                initialPrompt={askContext?.prompt}
                contextLabel={askContext?.contextLabel || derivedContextLabel}
                close={close}
              />
            )}
            <section hidden={mode !== 'find'}>
              <label className="jarvis-command-search">
                Find records and pages
                <input
                  ref={searchInput}
                  type="search"
                  placeholder="Search loaded records, pages, agents…"
                  value={query}
                  onChange={event => setQuery(event.target.value)}
                />
              </label>
              <p className="jarvis-command-scope">
                {import.meta.env.VITE_SHOWCASE ? 'Read-only sample data.' : 'Search loaded records.'} Task records include demonstrations and operator requests.
              </p>
              {stale && <p role="status">Last-known Hub records may be outdated. Refresh state before creating work.</p>}
              {store.runtime.identityLoading && <p role="status">Refreshing registered identities…</p>}
              {store.runtime.identityError && <p role="alert">Registered identity lookup is unavailable: {store.runtime.identityError}</p>}
              {question && <WorkspaceAnswer question={question} close={close} />}
              {matched.filter(group => group.items.length > 0).map(group => (
                <section key={group.name} className="jarvis-command-group" aria-label={group.name}>
                  <h3>{group.name}<span>{group.items.length} matching</span></h3>
                  {group.items.slice(0, 8).map(item => (
                    <button key={item.id} className="jarvis-command-result" onClick={item.open}>
                      <span className="jarvis-command-icon">
                        {item.icon === 'agent' || item.icon === 'identity' ? (
                          <AgentAvatar id={item.id} name={item.title} size="sm" />
                        ) : (
                          <CommandIcon kind={item.icon} />
                        )}
                      </span>
                      <span>
                        <strong>{item.title}</strong>
                        <small>{item.evidence}</small>
                        <small>{item.id}</small>
                      </span>
                      <span className="jarvis-command-destination">{item.destination}</span>
                      <CommandIcon kind="next" />
                    </button>
                  ))}
                  {group.items.length > 8 && <p>Showing 8 of {group.items.length}. Refine the search.</p>}
                </section>
              ))}
              {!question && !count && <p>No loaded records or pages match this search.</p>}
              {(!question || count > 0) && (
                <p className="jarvis-command-scope" role="status">
                  Showing {shown} of {count} matching loaded records and pages.
                </p>
              )}
            </section>
            <section hidden={mode !== 'create'}>
              {stale && <p role="status">New requests are unavailable while Hub state is stale. Refresh state and reconnect.</p>}
              {created ? (
                <div role="status">
                  <h3>Task created and queued</h3>
                  <p>{created.title}</p>
                  <p>{created.id}</p>
                  {created.warning && <p>{created.warning}</p>}
                  <button onClick={() => { store.runtime.setTaskId(created.id); visit('/runtime') }}>
                    Open planning for this task
                  </button>
                  <button onClick={() => { setCreated(null); setFormGeneration(value => value + 1) }}>
                    Start another request
                  </button>
                </div>
              ) : (
                <fieldset disabled={stale}>
                  <TaskCreateForm key={formGeneration} onCreated={(task, warning) => setCreated({ id: task.id, title: task.title, warning })} />
                </fieldset>
              )}
            </section>
          </>
        )}
      </dialog>
    </>
  )
}
