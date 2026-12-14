import { isSeededGoal } from '../state/goalProvenance'
import { Link } from 'react-router-dom'
import { useAppStore } from '../state/AppStore'
import { projectGroups } from '../state/projects'
import { matchesQuestion, type Question } from '../state/workspaceQuestions'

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
  system: 'System health',
}

export function WorkspaceAnswer({ question, close, projectId }: { question: Question; projectId?: string; close?: () => void }) {
  const { tasks, approvals, agents, system, selectTask, selectAgent, connection, resyncRequired, error, lastSync } = useAppStore()
  const stale = connection !== 'connected' || resyncRequired || error
  const scoped = projectId ? tasks.filter(task => task.projectId === projectId) : tasks
  const ids = new Set(scoped.map(task => task.id))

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
          <button key={agent.id} type="button" onClick={() => { close?.(); selectAgent(agent.id) }}>
            {agent.name} <small>{agent.role} · {agent.status.replaceAll('_', ' ')}</small>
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

  const records = question === 'approvals'
    ? approvals.filter(item => item.status === 'pending' && (!projectId || ids.has(item.taskId)))
    : typeof question === 'object'
      ? scoped.filter(item => item.id.toLowerCase() === question.search ||
        item.title.toLowerCase().replaceAll('’', "'").includes(question.search))
      : scoped.filter(item => matchesQuestion(item, question))

  return (
    <section className="workspace-answer" aria-live="polite">
      <strong>{projectId && <>{projectId} · </>}{typeof question === 'object' ? 'Matching tasks' : labels[question]} · {records.length}</strong>
      <p>
        {stale && !import.meta.env.VITE_SHOWCASE && 'Last-known data may be outdated. '}
        Loaded records include simulations. {question === 'queued' && 'Saved drafts can be queued without execution.'}{' '}
        {lastSync && !import.meta.env.VITE_SHOWCASE && <>Synced {new Date(lastSync).toLocaleTimeString()}.</>}
      </p>
      {typeof question === 'object' && !records.length && <p>Try the task ID or part of its title.</p>}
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
      {projectId && scoped.length > 0 && <Link to={'/projects?id=' + encodeURIComponent(projectId)} onClick={close}>Open project →</Link>}
      <Link to={question === 'approvals' ? '/approvals' : '/tasks'} onClick={close}>View all {question === 'approvals' ? 'approvals' : 'tasks'} →</Link>
    </section>
  )
}
