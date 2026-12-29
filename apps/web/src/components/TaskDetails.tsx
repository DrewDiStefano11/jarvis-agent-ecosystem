import { lazy, Suspense, useEffect, useRef, useState, type ReactNode } from 'react'
import { Link, useInRouterContext } from 'react-router-dom'
import { useAppStore } from '../state/AppStore'
import { projectTitle, projectVisual } from '../state/projectVisual'
import { ActionDrawer } from './ActionDrawer'
import { AgentAvatar } from './AgentAvatar'
import { NavIcon } from './NavIcon'
import { Progress, Status } from './Status'
import { PlannedWork } from './PlannedWork'
import { CoordinatedWork } from './CoordinatedWork'
import { TaskCreateForm } from './TaskCreateForm'
import '../styles/task-details.css'

const Planning = lazy(() => import('../pages/Runtime').then(module => ({ default: module.Runtime })))
const ApprovalInbox = lazy(() => import('../pages/Approvals').then(module => ({ default: module.Approvals })))
type DetailView = 'summary' | 'planning' | 'correction' | 'creation' | 'approvals'

function SafeTaskLink({ to, className, onClick, children }: { to: string; className?: string; onClick?: () => void; children: ReactNode }) {
  const inRouter = useInRouterContext()
  if (!inRouter) {
    return (
      <a href={to} className={className} onClick={event => { event.preventDefault(); onClick?.() }}>
        {children}
      </a>
    )
  }
  return <Link to={to} className={className} onClick={onClick}>{children}</Link>
}

export function TaskDetails() {
  const { tasks = [], agents = [], approvals = [], artifacts = [], auditEvents = [], results, selectedTaskId, selectTask, selectAgent, runtime, action, decomposition, coordination, system, loading, error, connection, resyncRequired, refresh } = useAppStore()
  const [view, setView] = useState<{ taskId: string | null; tab: DetailView }>({ taskId: selectedTaskId, tab: 'summary' })
  const [cancelling, setCancelling] = useState(false)
  const [cancelError, setCancelError] = useState<{ taskId: string; message: string } | null>(null)
  const [creationWarning, setCreationWarning] = useState('')
  const content = useRef<HTMLDivElement>(null)
  const previousView = useRef(`${selectedTaskId}:summary`)
  const task = tasks.find(item => item.id === selectedTaskId)
  const tab = view.taskId === selectedTaskId ? view.tab : 'summary'
  const executionId = task?.result?.startsWith('model-execution:') ? task.result.slice('model-execution:'.length) : ''
  const needsArtifact = tab === 'summary' && Boolean(executionId) && task?.status !== 'under_review'
  const refreshResults = results?.refresh
  const canDiscoverResults = !results?.loaded && !results?.loading && !results?.operatorMissing && !results?.error
  useEffect(() => {
    if (needsArtifact && canDiscoverResults) void refreshResults?.()
  }, [needsArtifact, canDiscoverResults, refreshResults])
  useEffect(() => {
    const signature = `${selectedTaskId}:${tab}`
    if (previousView.current === signature) return
    previousView.current = signature
    const target = content.current?.querySelector<HTMLElement>('input[name=title]:not(:disabled)') ?? content.current?.querySelector<HTMLElement>('.task-detail-navigation button[aria-pressed=true], .task-detail-navigation button')
    target?.focus()
  }, [selectedTaskId, tab])
  const show = (next: DetailView) => setView({ taskId: selectedTaskId, tab: next })
  const close = () => selectTask(null)
  const stale = Boolean(loading || !system || error || resyncRequired || connection !== 'connected')
  if (!task) return <ActionDrawer open title="Task unavailable" closeLabel="Close task details" onClose={close}><p>The selected task is not in the loaded snapshot. Refresh to confirm its availability.</p><button className="secondary" onClick={() => void refresh()}>Refresh state</button></ActionDrawer>
  const children = tasks.filter(item => item.parentTaskId === task.id)
  const timeline = auditEvents.filter(event => event.taskId === task.id).sort((a, b) => b.sequenceNumber - a.sequenceNumber).slice(0, 20)
  const relatedApprovals = approvals.filter(approval => task.approvalIds.includes(approval.id))
  const pending = relatedApprovals.filter(approval => approval.status === 'pending')
  const closed = ['completed', 'failed', 'cancelled'].includes(task.status)
  const correctable = ['under_review', 'failed', 'cancelled', 'completed'].includes(task.status)
  const plan = () => { runtime.setTaskId(task.id); show('planning') }
  const inspect = (id: string) => { selectTask(id); setView({ taskId: id, tab: 'summary' }) }
  const cancel = async () => {
    if (cancelling || stale || closed) return
    setCancelling(true); setCancelError(null)
    try { await action(`/api/tasks/${encodeURIComponent(task.id)}/cancel`) }
    catch (failure) { setCancelError({ taskId: task.id, message: failure instanceof Error ? failure.message : 'Cancellation failed' }) }
    finally { setCancelling(false) }
  }
  const assignedName = (id: string) => runtime.identities.find(identity => identity.id === id)?.display_name ?? agents.find(agent => agent.id === id)?.name ?? id
  const projectLabel = task.projectId ? projectTitle(task.projectId) : null
  const projectVis = task.projectId ? projectVisual(task.projectId) : null
  const reviewedArtifacts = (results?.artifacts ?? []).filter(item => item.taskId === task.id || task.artifactIds.includes(item.id))
  const acceptedOutput = executionId
    ? reviewedArtifacts.find(item => item.taskId === task.id && item.review.executionId === executionId) : undefined
  const firstApproval = relatedApprovals[0]
  const canOpenAgent = typeof selectAgent === 'function'
  const openAgentDrawer = (id: string) => {
    selectTask(null)
    selectAgent?.(id)
  }
  const askJarvisAboutTask = () => {
    selectTask(null)
    window.dispatchEvent(
      new CustomEvent('jarvis:ask', {
        detail: {
          prompt: `Analyze progress, blockers, and next actions for task "${task.title}"`,
          projectId: task.projectId ?? undefined,
          contextLabel: `Task · ${task.title}`,
        },
      }),
    )
  }
  return <ActionDrawer open title={task.title} closeLabel="Close task details" onClose={close}>
    <div ref={content} className="task-detail-workspace">
      <div className="task-detail-navigation"><button className="secondary" aria-pressed={tab === 'summary'} onClick={() => show('summary')}><NavIcon name="tasks"/>Task summary</button><button className="secondary" aria-pressed={tab === 'planning'} onClick={plan}><NavIcon name="planning"/>Planning & runtime</button>{relatedApprovals.length > 0 && <button className="secondary" aria-pressed={tab === 'approvals'} onClick={() => show('approvals')}><NavIcon name="attention"/>Approvals {pending.length > 0 ? `(${pending.length} pending)` : ''}</button>}</div>
      {tab === 'planning' ? <Suspense fallback={<p role="status">Loading planning...</p>}><Planning lockedTaskId={task.id} onInspectTask={inspect} onCreateTask={() => show('creation')} onCorrectTask={id => { selectTask(id); setView({ taskId: id, tab: 'correction' }) }}/></Suspense> : tab === 'approvals' ? <Suspense fallback={<p role="status">Loading approvals...</p>}><ApprovalInbox key={task.id} lockedTaskId={task.id} onInspectTask={inspect} onOpenPlanning={plan}/></Suspense> : tab === 'correction' || tab === 'creation' ? <>
        <h2>{tab === 'correction' ? 'Revise the request' : 'Create a new request'}</h2>{stale && <p role="status">Reconnect and refresh before creating work.</p>}{tab === 'correction' && !correctable ? <p>This task is still active. Inspect its progress or cancel it before creating a correction.</p> : <fieldset disabled={stale}><TaskCreateForm key={`${task.id}:${tab}`} source={tab === 'correction' ? task : undefined} onCreated={(created, warning) => { setCreationWarning(warning); inspect(created.id) }}/></fieldset>}
      </> : <>
        {creationWarning && <p role="status">{creationWarning}</p>}
        <div className="task-detail-title"><span className={`task-detail-emblem emblem-${task.status}`}><NavIcon name={task.error ? 'attention' : task.status === 'completed' ? 'approvals' : 'tasks'}/></span><div><p className="task-detail-kicker">Task · {task.priority} priority{task.projectId && projectVis && <> · <SafeTaskLink to={`/projects?id=${encodeURIComponent(task.projectId)}`} className="task-project-pill" onClick={close}><span className="task-project-dot" style={{ background: projectVis.color }} aria-hidden="true"/>{projectLabel}</SafeTaskLink></>}</p><h2>{task.title}</h2><Status value={task.status}/></div></div>
        {task.status === 'under_review' && executionId ? <p className="result-status">Awaiting your review</p> : <Progress value={task.progress} label="Reported task progress"/>}
        <p className="task-detail-status">{task.statusMessage}</p>
        {stale && <p className="task-detail-notice" role="status">Last-known task snapshot. Refresh before changing its state.</p>}
        <div className="task-detail-actions"><button className="primary" onClick={plan}><NavIcon name="planning"/>{task.result !== null ? 'Inspect runtime evidence' : 'Plan this task'}</button>{correctable && <button className="secondary" onClick={() => show('correction')}>Revise task input</button>}{pending.length > 0 && <button className="secondary" onClick={() => show('approvals')}>Review {pending.length} pending approval records</button>}<button type="button" className="secondary" onClick={askJarvisAboutTask}><NavIcon name="overview"/>Ask Jarvis</button><SafeTaskLink to={`/memory?node=${encodeURIComponent(`task:${task.id}`)}`} className="secondary task-detail-link-btn" onClick={close}>Memory Graph →</SafeTaskLink></div>
        <section className="task-detail-section"><h3>Original request</h3><p className="task-original-request">{task.request}</p>{task.correctionOfTaskId && <p className="muted">Corrected follow-up to <button className="link-button" onClick={() => inspect(task.correctionOfTaskId!)}>{tasks.find(item => item.id === task.correctionOfTaskId)?.title ?? task.correctionOfTaskId}</button></p>}{tasks.some(item => item.correctionOfTaskId === task.id) && <><h4>Corrected follow-ups</h4><ul>{tasks.filter(item => item.correctionOfTaskId === task.id).map(item => <li key={item.id}><button className="link-button" onClick={() => inspect(item.id)}>{item.title}</button> · {item.status}</li>)}</ul></>}</section>
        {task.error && <div className="task-detail-notice task-detail-error"><NavIcon name="attention"/><div><strong>{task.error.code}</strong><p>{task.error.message}</p></div></div>}
        {task.result !== null && <section className="task-detail-section saved-task-result">
          <div className="task-detail-section-heading"><NavIcon name="approvals"/><h3>Saved result</h3></div>
          {executionId ? <>
            {task.status === 'under_review' ? (
              <SafeTaskLink to={`/inbox?exec=${encodeURIComponent(executionId)}`} onClick={close}>Read and review output in Inbox →</SafeTaskLink>
            ) : acceptedOutput ? (
              <SafeTaskLink to={`/library?artifact=${encodeURIComponent(acceptedOutput.id)}`} onClick={close}>Open accepted output in Library →</SafeTaskLink>
            ) : results?.loaded ? (
              <p>No accepted deliverable for this execution is in the loaded Library.</p>
            ) : results?.operatorMissing ? (
              <p>Enable local result review in <SafeTaskLink to="/inbox" onClick={close}>Inbox</SafeTaskLink> to inspect accepted output.</p>
            ) : results?.error ? (
              <p role="alert">Could not load accepted output. <button type="button" className="link-button" onClick={() => void refreshResults?.()}>Retry result lookup</button></p>
            ) : <p role="status">Loading accepted output…</p>}
            <details><summary>Execution reference</summary><code>{task.result}</code></details>
          </> : <><p className="muted">Saved task evidence may include demonstration results. Inspect runtime evidence to verify model execution.</p><pre>{task.result}</pre></>}
        </section>}
        <section className="task-detail-section"><h3>Assignment and blockers</h3><dl className="task-detail-facts"><div><dt>Manager</dt><dd>{task.assignedManagerId ? (canOpenAgent ? <button type="button" className="task-agent-chip" onClick={() => openAgentDrawer(task.assignedManagerId!)}><AgentAvatar id={task.assignedManagerId} name={assignedName(task.assignedManagerId)} size="xs"/><span>{assignedName(task.assignedManagerId)}</span></button> : assignedName(task.assignedManagerId)) : 'Unassigned'}</dd></div><div><dt>Specialists</dt><dd>{task.assignedAgentIds.length ? (canOpenAgent ? <div className="task-agent-chip-list">{task.assignedAgentIds.map(id => <button key={id} type="button" className="task-agent-chip" onClick={() => openAgentDrawer(id)}><AgentAvatar id={id} name={assignedName(id)} size="xs" active={task.status === 'in_progress'}/><span>{assignedName(id)}</span></button>)}</div> : task.assignedAgentIds.map(assignedName).join(', ')) : 'None'}</dd></div><div><dt>Team status</dt><dd>{task.teamSelection?.status || 'Not started'}</dd></div><div><dt>Retries</dt><dd>{task.retryCount} / {task.maxRetries}</dd></div><div><dt>Blockers</dt><dd>{task.blockedBy.length ? task.blockedBy.map(id => <button key={id} className="link-button" disabled={!tasks.some(item => item.id === id)} onClick={() => inspect(id)}>{tasks.find(item => item.id === id)?.title ?? id}</button>) : 'None'}</dd></div></dl><p className="muted">Assignment names do not prove model execution. Demonstration agents and registered identities have separate runtimes.</p></section>
        <section className="task-detail-section"><PlannedWork record={decomposition.record} error={decomposition.error} execution={coordination.record}/><CoordinatedWork record={coordination.record} error={coordination.error}/></section>
        <section className="task-detail-section"><h3>Child tasks</h3>{children.length ? <ul className="task-detail-children">{children.map(child => <li key={child.id}><button className="link-button" onClick={() => inspect(child.id)}>{child.title}</button><Status value={child.status}/></li>)}</ul> : <p className="muted">No child tasks.</p>}</section>
        <section className="task-detail-section"><h3>Approvals {firstApproval && <SafeTaskLink to={`/approvals?id=${encodeURIComponent(firstApproval.id)}`} className="task-section-inline-link" onClick={close}>Workspace →</SafeTaskLink>}</h3>{relatedApprovals.length ? relatedApprovals.map(approval => <button type="button" className="task-detail-approval is-clickable" key={approval.id} onClick={() => show('approvals')}><span>{approval.title}</span><Status value={approval.status}/></button>) : <p className="muted">No approval records.</p>}</section>
        <section className="task-detail-section"><h3>Artifacts</h3>{reviewedArtifacts.map(item => <div className="task-detail-artifact" key={`reviewed:${item.id}`}><NavIcon name="library"/><div><strong>{item.name}</strong><p>{item.summary}</p><SafeTaskLink to={`/library?artifact=${encodeURIComponent(item.id)}`} className="task-section-inline-link" onClick={close}>Open deliverable in Library →</SafeTaskLink></div></div>)}{task.artifactIds.map(id => { const artifact = artifacts.find(item => item.id === id); return artifact ? <div className="task-detail-artifact" key={id}><NavIcon name="tasks"/><div><strong>{artifact.name}</strong><p>{artifact.summary}</p><small>Recorded simulated reference</small><code>{artifact.simulatedPath}</code></div></div> : !reviewedArtifacts.some(r => r.id === id) ? <p className="muted" key={id}>Artifact {id} is not in the loaded snapshot.</p> : null })}{(!needsArtifact || results?.loaded) && !task.artifactIds.length && !reviewedArtifacts.length && <p className="muted">No artifacts yet.</p>}</section>
        <section className="task-detail-section"><h3>Timeline <SafeTaskLink to={`/audit?task=${encodeURIComponent(task.id)}`} className="task-section-inline-link" onClick={close}>Open in Activity →</SafeTaskLink></h3>{timeline.length ? <ol className="task-evidence-timeline">{timeline.map(event => <li key={event.id}><span aria-hidden="true"/><div><strong>{event.summary}</strong><time dateTime={event.timestamp}>{new Date(event.timestamp).toLocaleString()}</time><details><summary>Event record</summary><small>Sequence {event.sequenceNumber} · {event.correlationId}</small></details></div></li>)}</ol> : <p className="muted">No task events yet.</p>}<p className="muted">Up to 20 loaded events for this task, newest first.</p></section>
        <details className="task-detail-section task-technical-details"><summary>Record and team details</summary><dl className="task-detail-facts"><div><dt>Task ID</dt><dd><code>{task.id}</code></dd></div><div><dt>Created</dt><dd>{new Date(task.createdAt).toLocaleString()}</dd></div><div><dt>Updated</dt><dd>{new Date(task.updatedAt).toLocaleString()}</dd></div>{task.completedAt && <div><dt>Completed</dt><dd>{new Date(task.completedAt).toLocaleString()}</dd></div>}</dl>{task.teamSelection && <><h4>Required capabilities</h4><ul>{task.teamSelection.requiredCapabilities.map(capability => <li key={capability}>{capability}</li>)}</ul>{task.teamSelection.optionalCapabilities.length > 0 && <><h4>Optional capabilities</h4><ul>{task.teamSelection.optionalCapabilities.map(capability => <li key={capability}>{capability}</li>)}</ul></>}<h4>Team rationale</h4><ul>{task.teamSelection.rationaleSummaries.map(reason => <li key={reason.agentId}><strong>{assignedName(reason.agentId)}:</strong> {reason.rationale}</li>)}</ul></>}</details>
        <div className="task-detail-cancel"><p>{closed ? 'This task is closed. Its saved evidence remains available.' : 'Cancel this request when its work is no longer needed.'}</p><button className="danger-button" disabled={cancelling || stale || closed} onClick={() => void cancel()}>{cancelling ? 'Cancelling...' : 'Cancel task'}</button></div>{cancelError?.taskId === task.id && <p role="alert">{cancelError.message}</p>}
      </>}
    </div>
  </ActionDrawer>
}
