import { isSeededGoal } from '../state/goalProvenance'
import { Link } from 'react-router-dom'
import { useAppStore } from '../state/AppStore'
import { projectGroups } from '../state/projects'
import { projectTitle } from '../state/projectVisual'
import { matchesQuestion, type Question } from '../state/workspaceQuestions'
import { AgentAvatar } from './AgentAvatar'

const labels: Record<Exclude<Question, object>, string> = {
  completed: 'Completed tasks',
  approvals: 'Pending approvals',
  active: 'Tasks in progress',
  queued: 'Queued task records',
  blocked: 'Tasks blocked by dependencies',
  failed: 'Failed tasks',
  briefing: 'Workspace briefing',
  agents: 'Workforce status',
  projects: 'Project workspaces',
  deliverables: 'Accepted deliverables',
  system: 'System health',
}

export function WorkspaceAnswer({ question, close, projectId }: { question: Question; projectId?: string; close?: () => void }) {
  const { tasks = [], approvals = [], agents = [], results, system, selectTask, selectAgent, connection, resyncRequired, error, lastSync } = useAppStore()
  const stale = connection !== 'connected' || resyncRequired || error
  const scoped = projectId ? tasks.filter(task => task.projectId === projectId) : tasks
  const ids = new Set(scoped.map(task => task.id))
  const reviewedArtifacts = results?.artifacts ?? []

  if (question === 'briefing') {
    const completed = scoped.filter(t => t.status === 'completed').length
    const active = scoped.filter(t => ['in_progress', 'planning', 'assigned'].includes(t.status)).length
    const queued = scoped.filter(t => t.status === 'queued').length
    const pendingApprovals = approvals.filter(a => a.status === 'pending' && (!projectId || ids.has(a.taskId))).length
    const blocked = scoped.filter(t => t.blockedBy.length > 0 || t.status === 'failed').length
    return (
      <section className="workspace-answer" aria-live="polite">
        <strong>{projectId && <>{projectId} · </>}Workspace briefing</strong>
        <p>{completed} completed · {active} active · {queued} queued · {pendingApprovals} pending approvals · {blocked} blocked/failed.</p>
        <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap' }}>
          <Link to="/inbox" onClick={close}>Open Inbox →</Link>
          <Link to="/tasks" onClick={close}>Open Tasks →</Link>
        </div>
      </section>
    )
  }

  if (question === 'agents') {
    return (
      <section className="workspace-answer" aria-live="polite">
        <strong>Loaded demonstration agents · {agents.length}</strong>
        <p>Simulation roles only; runtime identities are configured in Workforce &amp; Planning.</p>
        {agents.slice(0, 5).map(agent => (
          <button
            key={agent.id}
            type="button"
            style={{ display: 'flex', alignItems: 'center', gap: 10 }}
            onClick={() => { close?.(); selectAgent(agent.id) }}
          >
            <AgentAvatar id={agent.id} name={agent.name} size="xs" active={agent.status !== 'idle'} />
            <span>
              {agent.name} <small>{agent.role} · {agent.status.replaceAll('_', ' ')}</small>
            </span>
          </button>
        ))}
        <Link to="/agents" onClick={close}>Open Agents →</Link>
      </section>
    )
  }

  if (question === 'projects') {
    const groups = [...projectGroups(tasks).entries()]
    return (
      <section className="workspace-answer" aria-live="polite">
        <strong>Projects · {groups.length}</strong>
        <p>Grouped by the project ID on loaded task records.</p>
        {groups.slice(0, 5).map(([key, items]) => (
          <Link key={key || 'unassigned'} to={'/projects?id=' + encodeURIComponent(key)} onClick={close}>
            {key || 'Unassigned'} ({items.length} tasks) →
          </Link>
        ))}
        <Link to="/projects" onClick={close}>Open Projects →</Link>
      </section>
    )
  }

  if (question === 'deliverables') {
    return (
      <section className="workspace-answer" aria-live="polite">
        <strong>Accepted deliverables · {reviewedArtifacts.length}</strong>
        <p>Verified results accepted from review and indexed in Library.</p>
        {reviewedArtifacts.slice(0, 5).map(item => (
          <Link key={item.id} to={'/library?artifact=' + encodeURIComponent(item.id)} onClick={close}>
            {item.name} · {item.summary} →
          </Link>
        ))}
        <Link to="/library" onClick={close}>Open Library →</Link>
      </section>
    )
  }

  if (question === 'system') {
    return (
      <section className="workspace-answer" aria-live="polite">
        <strong>System health · {system?.status ?? 'unavailable'}</strong>
        <p>
          Connection: {connection} · Emergency stop: {system?.emergencyStop ? 'ACTIVE' : 'off'} · Database: {system?.databaseHealthy ? 'healthy' : 'unavailable'}.
        </p>
        <Link to="/system" onClick={close}>Open System →</Link>
      </section>
    )
  }

  const searchAgents = typeof question === 'object'
    ? agents.filter(a => a.id.toLowerCase() === question.search || a.name.toLowerCase().includes(question.search) || a.role.toLowerCase().includes(question.search))
    : []
  const matchingAgentIds = new Set(searchAgents.map(a => a.id))

  const records = question === 'approvals'
    ? approvals.filter(item => item.status === 'pending' && (!projectId || ids.has(item.taskId)))
    : typeof question === 'object'
      ? scoped.filter(item => item.id.toLowerCase() === question.search ||
        item.title.toLowerCase().replaceAll('’', "'").includes(question.search) ||
        (item.assignedAgentIds ?? []).some(id => matchingAgentIds.has(id)) ||
        (Boolean(item.assignedManagerId) && matchingAgentIds.has(item.assignedManagerId!)))
      : scoped.filter(item => matchesQuestion(item, question))
  const searchProjects = typeof question === 'object'
    ? [...projectGroups(tasks).entries()].filter(([key]) => key && (key.toLowerCase().includes(question.search) || projectTitle(key).toLowerCase().includes(question.search)))
    : []
  const searchDeliverables = typeof question === 'object'
    ? reviewedArtifacts.filter(item => item.name.toLowerCase().includes(question.search) || item.summary.toLowerCase().includes(question.search) || item.id.toLowerCase() === question.search)
    : []

  const hasAnyMatches = records.length > 0 || searchAgents.length > 0 || searchProjects.length > 0 || searchDeliverables.length > 0

  return (
    <section className="workspace-answer" aria-live="polite">
      <strong>{projectId && <>{projectId} · </>}{typeof question === 'object' ? 'Matching tasks' : labels[question]} · {records.length}</strong>
      <p>
        {stale && !import.meta.env.VITE_SHOWCASE && 'Last-known data may be outdated. '}
        Loaded records include simulations. {question === 'queued' && 'Saved drafts can be queued without execution.'}{' '}
        {lastSync && !import.meta.env.VITE_SHOWCASE && <>Synced {new Date(lastSync).toLocaleTimeString()}.</>}
      </p>
      {typeof question === 'object' && !hasAnyMatches && <p>Try the task ID or part of its title.</p>}
      {records.length > 5 && <p>Showing five matches. Open the full list for more.</p>}
      {records.slice(0, 5).map(item => (
        <button
          key={item.id}
          type="button"
          onClick={() => {
            close?.()
            selectTask('taskId' in item ? item.taskId : item.id)
          }}
        >
          {item.title} <small>{isSeededGoal('taskId' in item ? item.taskId : item.id) && 'Demo · '}{item.status.replaceAll('_', ' ')}</small>
          {typeof question === 'object' && 'statusMessage' in item && <span>{item.statusMessage}</span>}
        </button>
      ))}
      {searchAgents.slice(0, 3).map(agent => (
        <button
          key={`agent:${agent.id}`}
          type="button"
          style={{ display: 'flex', alignItems: 'center', gap: 10 }}
          onClick={() => {
            close?.()
            selectAgent(agent.id)
          }}
        >
          <AgentAvatar id={agent.id} name={agent.name} size="xs" active={agent.status !== 'idle'} />
          <span>{agent.name} <small>Agent · {agent.role}</small></span>
        </button>
      ))}
      {searchProjects.slice(0, 3).map(([key, items]) => (
        <Link key={`proj:${key}`} to={'/projects?id=' + encodeURIComponent(key)} onClick={close}>
          Project: {projectTitle(key)} ({items.length} tasks) →
        </Link>
      ))}
      {searchDeliverables.slice(0, 3).map(item => (
        <Link key={`deliv:${item.id}`} to={'/library?artifact=' + encodeURIComponent(item.id)} onClick={close}>
          Deliverable: {item.name} →
        </Link>
      ))}
      {projectId && scoped.length > 0 && <Link to={'/projects?id=' + encodeURIComponent(projectId)} onClick={close}>Open project →</Link>}
      <Link to={question === 'approvals' ? '/approvals' : '/tasks'} onClick={close}>View all {question === 'approvals' ? 'approvals' : 'tasks'} →</Link>
    </section>
  )
}
