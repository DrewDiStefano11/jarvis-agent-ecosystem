import { isSeededGoal } from '../state/goalProvenance'
import { Link } from 'react-router-dom'
import { useAppStore } from '../state/AppStore'
import { projectGroups } from '../state/projects'
import { projectTitle } from '../state/projectVisual'
import { matchesQuestion, recordedCompletions, taskLabel, type Question } from '../state/workspaceQuestions'
import { AgentAvatar } from './AgentAvatar'

const labels: Record<Exclude<Question, object>, string> = {
  completed: 'Completed tasks',
  approvals: 'Pending approvals',
  attention: 'Needs attention',
  active: 'Active task records',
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
  const search = typeof question === 'object'
  const demo = Boolean(import.meta.env.VITE_SHOWCASE)
  const visible = (id: string) => search || demo || !isSeededGoal(id)
  const scoped = tasks.filter(task => visible(task.id) && (!projectId || task.projectId === projectId))
  const completions = recordedCompletions(scoped)
  const note = demo ? 'Demonstration data.' : 'Loaded task records exclude built-in demos.'
  const freshness = stale && !demo ? 'Last-known data may be outdated. ' : ''
  const ids = new Set(scoped.map(task => task.id))
  const reviewStatus = results?.loading ? 'Loading' : !results?.actorId || results.loaded === false || results.error ? 'Unavailable' : null
  const reviewedArtifacts = (reviewStatus ? [] : results?.artifacts ?? []).filter(item => visible(item.taskId) && (!projectId || ids.has(item.taskId)))
  const pending = approvals.filter(item => item.status === 'pending' && visible(item.taskId) && (!projectId || ids.has(item.taskId)))

  if (question === 'attention') {
    const outputs = (results?.items ?? []).filter(item =>
      visible(item.execution.taskId) && (!projectId || ids.has(item.execution.taskId)))
    return (
      <section className="workspace-answer" aria-live="polite">
        <strong>Needs attention</strong>
        <p>{freshness}{note}</p>
        <p>Pending approvals · {pending.length} · Output reviews · {reviewStatus ?? outputs.length}</p>
        {!reviewStatus && <p>Output reviews include up to 100 records visible to the current reviewer.</p>}
        <p>Failed tasks · {scoped.filter(item => item.status === 'failed').length} · Waiting on dependencies · {scoped.filter(item => matchesQuestion(item, 'blocked')).length}</p>
        <Link to="/inbox" onClick={close}>Open Inbox →</Link>
        <Link to="/tasks" onClick={close}>Open Tasks →</Link>
      </section>
    )
  }

  if (question === 'briefing') {
    const completed = completions.length
    const active = scoped.filter(t => matchesQuestion(t, 'active')).length
    const queued = scoped.filter(t => t.status === 'queued').length
    const pendingApprovals = pending.length
    const blocked = scoped.filter(t => matchesQuestion(t, 'blocked') || t.status === 'failed').length
    return (
      <section className="workspace-answer" aria-live="polite">
        <strong>{projectId && <>{projectId} · </>}Workspace briefing</strong>
        <p>{freshness}{note} Completions require a recorded time.</p>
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
    const groups = [...projectGroups(scoped).entries()]
    return (
      <section className="workspace-answer" aria-live="polite">
        <strong>Projects · {groups.length}</strong>
        <p>{freshness}{note} Grouped by project ID.</p>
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
        <strong>Accepted deliverables · {reviewStatus ?? reviewedArtifacts.length}</strong>
        <p>{freshness}{reviewStatus === 'Unavailable' ? 'Open Library to check reviewer access and refresh results.' : reviewStatus === 'Loading' ? 'Checking reviewer access and saved results.' : 'Includes up to 100 accepted records visible to the current reviewer in Library.'}</p>
        {reviewedArtifacts.slice(0, 5).map(item => (
          <Link key={item.id} to={'/library?artifact=' + encodeURIComponent(item.id)} onClick={close}>
            {taskLabel(item.name)} · {taskLabel(item.summary)} →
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
          Connection: {connection} · Emergency stop {system ? system.emergencyStop ? 'ACTIVE' : 'off' : 'unknown'} · Database: {system?.databaseHealthy ? 'healthy' : 'unavailable'}.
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
    ? pending
    : typeof question === 'object'
      ? scoped.filter(item => item.id.toLowerCase() === question.search ||
        taskLabel(item.title).toLowerCase().replaceAll('’', "'").includes(question.search) ||
        (item.assignedAgentIds ?? []).some(id => matchingAgentIds.has(id)) ||
        (Boolean(item.assignedManagerId) && matchingAgentIds.has(item.assignedManagerId!)))
      : question === 'completed' ? completions : scoped.filter(item => matchesQuestion(item, question))
  const searchProjects = typeof question === 'object'
    ? [...projectGroups(tasks).entries()].filter(([key]) => key && (key.toLowerCase().includes(question.search) || projectTitle(key).toLowerCase().includes(question.search)))
    : []
  const searchDeliverables = typeof question === 'object'
    ? reviewedArtifacts.filter(item => taskLabel(item.name).toLowerCase().includes(question.search) || taskLabel(item.summary).toLowerCase().includes(question.search) || item.id.toLowerCase() === question.search)
    : []

  const hasAnyMatches = records.length > 0 || searchAgents.length > 0 || searchProjects.length > 0 || searchDeliverables.length > 0

  return (
    <section className="workspace-answer" aria-live="polite">
      <strong>{projectId && <>{projectId} · </>}{typeof question === 'object' ? 'Matching tasks' : labels[question]} · {records.length}</strong>
      <p>
        {freshness}{search ? 'Search includes labeled demonstrations.' : note}{' '}
        {question === 'blocked' && <>Runtime blocker · {system?.emergencyStop ? 'Emergency stop' : system?.autonomousWorker?.reasonCode?.replaceAll('_', ' ') ?? 'Check System for other limits'}. </>}
        {question === 'queued' && 'Saved drafts can be queued without execution.'}
        {question === 'active' && 'Includes planning, assigned, in-progress and retrying tasks.'}
        {question === 'completed' && 'Completion times alone do not verify autonomous execution or deployment.'}{' '}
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
          {taskLabel(item.title)} <small>{isSeededGoal('taskId' in item ? item.taskId : item.id) && 'Demo · '}{item.status.replaceAll('_', ' ')}</small>
          {question === 'completed' && 'completedAt' in item && item.completedAt && <time dateTime={item.completedAt}>{new Date(item.completedAt).toLocaleString()}</time>}
          {typeof question === 'object' && 'statusMessage' in item && <span>{taskLabel(item.statusMessage)}</span>}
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
          Deliverable: {taskLabel(item.name)} →
        </Link>
      ))}
      {projectId && scoped.length > 0 && <Link to={'/projects?id=' + encodeURIComponent(projectId)} onClick={close}>Open project →</Link>}
      <Link to={question === 'approvals' ? '/approvals' : '/tasks'} onClick={close}>View all {question === 'approvals' ? 'approvals' : 'tasks'} →</Link>
    </section>
  )
}
