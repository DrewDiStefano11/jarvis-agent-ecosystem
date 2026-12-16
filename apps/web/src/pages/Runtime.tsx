import { useEffect, useState } from 'react'
import { motion, useReducedMotion } from 'motion/react'
import { Link, useSearchParams } from 'react-router-dom'
import { NewTaskButton } from '../components/NewTaskButton'
import { NavIcon } from '../components/NavIcon'
import { AgentAvatar } from '../components/AgentAvatar'
import { WorkspaceAtmosphereCanvas } from '../components/WorkspaceAtmosphereCanvas'
import '../styles/planning-workspace.css'
import { RuntimeRunHistory } from '../components/RuntimeRunHistory'
import { CoordinatedWork } from '../components/CoordinatedWork'
import { request } from '../api/client'
import { ToolExecutionHistory, ToolExecutionPanel } from '../components/ToolExecutionPanel'
import { newPlanningSubmission, submitPlanning, type PlanningSubmission } from '../api/planning'
import { useAppStore } from '../state/AppStore'
import { Status } from '../components/Status'
import { PlannedWork } from '../components/PlannedWork'
import {
  forgetPlanningSubmission,
  readPlanningRecovery,
  rememberPlanningSubmission,
  restorePlanningSubmission,
  type SavedPlanningSubmission,
} from '../state/planningRecovery'

export function Runtime({
  onInspectTask,
  onCreateTask,
  onCorrectTask,
  lockedTaskId,
}: {
  lockedTaskId?: string
  onInspectTask?: (id: string) => void
  onCreateTask?: () => void
  onCorrectTask?: (id: string) => void
} = {}) {
  const reducedMotion = useReducedMotion()
  const [searchParams] = useSearchParams()
  const [mode, setMode] = useState<'planning' | 'workspace'>(searchParams.get('mode') === 'workspace' ? 'workspace' : 'planning')
  const { runtime, tools, tasks, system, refresh, selectTask, decomposition, coordination, loading, error, connection, resyncRequired } = useAppStore()
  const { identities, loadIdentities, actorId, selectActor, taskId, setTaskId, executions, refreshRuntime } = runtime
  const [targetId, setTargetId] = useState('')
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const [pending, setPending] = useState<PlanningSubmission | null>(null)
  const [recovery, setRecovery] = useState(readPlanningRecovery)
  const [storageWarning, setStorageWarning] = useState('')
  const [taskPreparedState, setTaskPreparedState] = useState<{ id: string; prepared: boolean } | null>(null)
  const taskPrepared = taskPreparedState?.id === taskId ? taskPreparedState.prepared : null
  const stale = Boolean(loading || !system || error || resyncRequired || connection !== 'connected')
  const worker = system?.autonomousWorker

  useEffect(() => {
    const paramTask = searchParams.get('task')
    if (!lockedTaskId && paramTask && paramTask !== taskId) {
      setTaskId(paramTask)
    }
  }, [lockedTaskId, searchParams, setTaskId, taskId])

  useEffect(() => {
    let active = true
    if (!taskId) return
    request<{ actorId: string; workerActorConfigured: boolean }>(`/api/local-planning/setup?taskId=${encodeURIComponent(taskId)}`)
      .then(res => { if (active) setTaskPreparedState({ id: taskId, prepared: res.workerActorConfigured }) })
      .catch(() => { if (active) setTaskPreparedState({ id: taskId, prepared: false }) })
    return () => { active = false }
  }, [taskId])

  useEffect(() => {
    void loadIdentities().catch(caught => setMessage(caught instanceof Error ? caught.message : 'Cannot load identities'))
  }, [loadIdentities])

  useEffect(() => {
    const reload = () => setRecovery(readPlanningRecovery())
    window.addEventListener('storage', reload)
    return () => window.removeEventListener('storage', reload)
  }, [])

  const active = identities.filter(identity => identity.lifecycle_state === 'active' && identity.is_enabled)
  const workerActorId = worker?.workerActorId
  const workerActor = active.find(identity => identity.id === workerActorId)
  const task = tasks.find(item => item.id === taskId)
  const taskScopeMatches = (!lockedTaskId || lockedTaskId === taskId) && (!pending || pending.task.id === taskId)
  const scopedRecovery = recovery.items.filter(saved => !lockedTaskId || saved.taskId === lockedTaskId)
  useEffect(() => { if (lockedTaskId && taskId !== lockedTaskId) setTaskId(lockedTaskId) }, [lockedTaskId, taskId, setTaskId])

  const identityBlock = !workerActorId
    ? 'Configure JARVIS_AUTONOMOUS_WORKER_ACTOR_ID and restart the local services before queueing a plan.'
    : !workerActor
      ? 'The configured worker identity is unavailable or inactive. Check its identity configuration before queueing a plan.'
      : taskPrepared !== true
        ? 'The planner is not prepared for this task. Prepare it before queueing.'
        : (pending?.actorId ?? actorId) !== workerActorId
          ? pending
            ? 'The configured worker identity changed. Inspect history and clear this submission before queueing with the current worker.'
            : 'Select the configured worker identity to queue a plan. Other identities remain available for authorized history.'
          : null

  const canQueue = !busy && !stale && taskScopeMatches && !identityBlock && Boolean(actorId && targetId && task)
    && Boolean(task && ['queued', 'retrying'].includes(task.status))
    && Boolean(worker?.enabled && worker.providerReady) && !system?.emergencyStop

  const recover = async (saved: SavedPlanningSubmission) => {
    if (busy || pending) return
    if (lockedTaskId && saved.taskId !== lockedTaskId) {
      setMessage('This saved submission belongs to a different task. Open its task to inspect or retry it.')
      return
    }
    const originalTask = tasks.find(item => item.id === saved.taskId)
    if (!originalTask) {
      setMessage('The saved task is not available. Refresh the Hub or inspect its durable history before creating replacement work.')
      return
    }
    setBusy(true)
    try {
      const restored = await restorePlanningSubmission(saved, originalTask)
      selectActor(restored.actorId)
      setTargetId(restored.targetId)
      setTaskId(originalTask.id)
      setPending(restored)
      setMode(restored.responseFormat === 'workspace_plan_json_v1' ? 'workspace' : 'planning')
      setMessage('Saved submission recovered. Inspect its history, then retry with the original command IDs if needed. Recovery does not queue work automatically.')
    } catch (caught) {
      setMessage(caught instanceof Error ? caught.message : 'Cannot recover the saved submission')
    } finally { setBusy(false) }
  }

  const forget = (id: string) => {
    const storageWarn = forgetPlanningSubmission(id)
    setStorageWarning(storageWarn)
    setRecovery(readPlanningRecovery())
    if (pending?.id === id) setPending(null)
    setMessage(storageWarn ? 'The form was cleared, but its saved retry ID remains in browser storage.' : 'Saved retry ID forgotten. Existing work remains in durable history; this does not cancel a task or run.')
  }

  const prepare = async () => {
    if (!task || busy || stale || !taskScopeMatches || system?.emergencyStop) return
    setBusy(true)
    setMessage('')
    try {
      const result = await request<{ actorId: string; workerActorConfigured: boolean }>('/api/local-planning/setup', {
        method: 'POST',
        body: JSON.stringify({ taskId: task.id }),
      })
      await Promise.all([loadIdentities(), refresh()])
      selectActor(result.actorId)
      setTargetId(result.actorId)
      setTaskPreparedState({ id: task.id, prepared: result.workerActorConfigured })
      setMessage(result.workerActorConfigured
        ? 'Local planner prepared for this task. Queue the plan when ready.'
        : `Local planner prepared. Set JARVIS_AUTONOMOUS_WORKER_ACTOR_ID=${result.actorId} in the local worker configuration, then start the configured worker.`)
    } catch (caught) {
      setMessage(caught instanceof Error ? caught.message : 'Local planner setup failed')
    } finally { setBusy(false) }
  }

  const queue = async () => {
    if (!task || !actorId || !targetId || !canQueue) return
    setBusy(true)
    const submission = pending ?? newPlanningSubmission(task, actorId, targetId, mode)
    setPending(submission)
    try {
      setStorageWarning(await rememberPlanningSubmission(submission))
      setRecovery(readPlanningRecovery())
      const { snapshot: run, contextCategories } = await submitPlanning(submission)
      setMessage(`Queued ${run.specification.run_id}. The configured local worker will claim eligible work. Context categories supplied: ${contextCategories.join(', ')}.`)
      setPending(null)
      setStorageWarning(forgetPlanningSubmission(submission.id))
      setRecovery(readPlanningRecovery())
      try { await Promise.all([refresh(), refreshRuntime()]) }
      catch { setMessage(`Queue acknowledged for ${run.specification.run_id}. Status refresh failed; refresh runtime history to inspect progress.`) }
    } catch (caught) {
      setMessage(caught instanceof Error ? caught.message : 'Planning submission failed')
    } finally { setBusy(false) }
  }

  const standalone = !lockedTaskId && !onCreateTask && !onCorrectTask && !onInspectTask
  const stageNum = canQueue ? 3 : taskPrepared ? 2 : 1

  return (
    <motion.div
      className={`planning-workspace ${standalone ? 'planning-studio-shell ws-obsidian-shell' : ''}`}
      initial={reducedMotion ? undefined : { opacity: 0 }}
      animate={{ opacity: 1 }}
      transition={{ duration: 0.2 }}
    >
      {standalone && (
        <WorkspaceAtmosphereCanvas
          variant="flow"
          accentHex={canQueue ? '#34d399' : '#a78bfa'}
          secondaryHex="#38bdf8"
          intensity={Math.min(1, (worker?.activeExecutionCount ?? 0) / 4)}
        />
      )}
      <header className="plan-command-bar">
        <div className="plan-bar-left">
          <div>
            <p className="eyebrow">Strategic Intelligence Workspace</p>
            <h1>Planning workspace</h1>
          </div>
          <div className="plan-pill-strip" aria-label="Planning readiness summary">
            <span className={`plan-pill ${worker?.enabled && worker.providerReady ? 'is-emerald' : 'is-warn'}`}>
              {worker?.enabled && worker.providerReady ? <span className="ws-live-pulse" aria-hidden="true" /> : <i aria-hidden="true" />}
              {!worker ? 'Status unavailable' : worker.enabled ? worker.status.replaceAll('_', ' ') : 'Local execution disabled'}
            </span>
            <span className="plan-pill">
              <i aria-hidden="true" />
              {!worker ? 'Provider unavailable' : worker.providerReady ? 'Provider configured' : 'Provider not configured'}
            </span>
            <span className="plan-pill">Stage {stageNum}/3</span>
          </div>
        </div>
        <div className="plan-bar-right">
          {standalone && <Link to="/tasks">Open Tasks →</Link>}
          {standalone && <Link to="/approvals">Approvals →</Link>}
          {onCreateTask ? (
            <button type="button" className="primary" disabled={busy || Boolean(pending)} onClick={onCreateTask}>
              <NavIcon name="plus" />New task
            </button>
          ) : (
            <NewTaskButton disabled={busy || Boolean(pending)} onInspectTask={onInspectTask} onPlanTask={setTaskId} />
          )}
        </div>
      </header>

      <div className="planning-availability">
        <NavIcon name="provider" />
        <strong>{!worker ? 'Execution status unavailable' : worker.enabled ? worker.status.replaceAll('_', ' ') : 'Local execution disabled'}</strong>
        <span>{!worker ? 'Provider status unavailable' : worker.providerReady ? 'Provider configured' : 'Provider not configured'}</span>
      </div>

      {task && (
        <div className="planning-task-context">
          <NavIcon name="tasks" />
          <div style={{ flex: 1 }}>
            <strong>{task.title}</strong>
            <span><Status value={task.status} />{task.priority} priority</span>
          </div>
          {standalone && (
            <button type="button" className="secondary" onClick={() => selectTask(task.id)}>
              Inspect Task →
            </button>
          )}
        </div>
      )}

      <ol className="planning-steps" aria-label="Planning steps">
        <li className={task ? 'step-ready' : 'step-current'}>
          <span>1</span>
          <div>
            <strong>Choose request</strong>
            <small>{task ? 'Request selected' : 'Select the outcome to plan'}</small>
          </div>
        </li>
        <li className={taskPrepared ? 'step-ready' : task ? 'step-current' : ''}>
          <span>2</span>
          <div>
            <strong>Prepare planner</strong>
            <small>{taskPrepared ? 'Prepared for this task' : 'Task-scoped identity setup'}</small>
          </div>
        </li>
        <li className={canQueue ? 'step-current' : ''}>
          <span>3</span>
          <div>
            <strong>Queue plan</strong>
            <small>{pending ? 'Review uncertain submission' : canQueue ? 'Ready for explicit submission' : 'Readiness and permission required'}</small>
          </div>
        </li>
      </ol>

      {stale && (
        <p className="planning-status" role="status">Last-known planning state. Reconnect and refresh before preparing or queueing work.</p>
      )}

      <div className="plan-studio-grid">
        <div className="plan-left-stage">
          {/* Interactive Strategic Planning Gate & Pipeline Flow Diagram */}
          <div className="plan-flow-card">
            <div className="plan-flow-head">
              <strong>Strategic Decomposition &amp; Authorization Pipeline</strong>
              <span>{mode === 'workspace' ? 'Workspace Actions Mode' : 'Direct Advice Mode ($0.00 bounded)'}</span>
            </div>
            <svg viewBox="0 0 660 86" role="img" aria-label="Planning admission and execution safety pipeline">
              <defs>
                <marker id="planPipeArrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse">
                  <path d="M 0 1 L 8 5 L 0 9 z" fill="rgba(167, 139, 250, 0.72)" />
                </marker>
              </defs>
              <path d="M 152 43 L 172 43" fill="none" stroke={task ? '#34d399' : 'rgba(167, 139, 250, 0.35)'} strokeWidth="2" markerEnd="url(#planPipeArrow)" pointerEvents="none" />
              <path d="M 330 43 L 350 43" fill="none" stroke={taskPrepared ? '#34d399' : 'rgba(167, 139, 250, 0.35)'} strokeWidth="2" markerEnd="url(#planPipeArrow)" pointerEvents="none" />
              <path d="M 498 43 L 518 43" fill="none" stroke={canQueue ? '#34d399' : 'rgba(167, 139, 250, 0.35)'} strokeWidth="2" markerEnd="url(#planPipeArrow)" pointerEvents="none" />
              {!reducedMotion && (canQueue || taskPrepared || (worker?.activeExecutionCount ?? 0) > 0) && (
                <circle r="3.4" fill="#34d399" pointerEvents="none">
                  <animateMotion dur="2.6s" repeatCount="indefinite" path="M 30 43 L 628 43" />
                </circle>
              )}
              {[
                { x: 8, w: 144, label: '1. Select Request', sub: task ? task.status.replaceAll('_', ' ') : 'No task picked', on: Boolean(task), current: !task },
                { x: 174, w: 156, label: '2. Scoped Planner', sub: taskPrepared ? 'Identity ready' : 'Needs setup', on: Boolean(taskPrepared), current: Boolean(task) && !taskPrepared },
                { x: 352, w: 146, label: '3. Plan Queue', sub: canQueue ? 'Eligible' : 'Policy check', on: canQueue, current: Boolean(taskPrepared) && !canQueue },
                { x: 520, w: 132, label: 'Approval Gate', sub: mode === 'workspace' ? 'Exact confirm' : 'Human review', on: false, current: false },
              ].map(stage => (
                <g key={stage.label}>
                  <rect
                    x={stage.x}
                    y="12"
                    width={stage.w}
                    height="62"
                    rx="11"
                    fill={stage.on ? 'rgba(16, 42, 36, 0.65)' : stage.current ? 'rgba(30, 24, 58, 0.96)' : 'rgba(13, 14, 24, 0.92)'}
                    stroke={stage.on ? '#34d399' : stage.current ? '#a78bfa' : 'rgba(255, 255, 255, 0.14)'}
                    strokeWidth={stage.on || stage.current ? 1.6 : 1}
                  />
                  <circle cx={stage.x + 15} cy="34" r="3.5" fill={stage.on ? '#34d399' : stage.current ? '#a78bfa' : '#64748b'} />
                  <text x={stage.x + 25} y="37" fill="#f3f4f6" fontSize="11.2" fontWeight="600">{stage.label}</text>
                  <text x={stage.x + 15} y="56" fill={stage.on ? '#a7f3d0' : '#9ca3af'} fontSize="9.8">{stage.sub}</text>
                </g>
              ))}
            </svg>
          </div>

          <section className="panel planning-request">
            <div className="planning-section-heading"><NavIcon name="planning" /><h2>Queue a local plan</h2></div>
            {(storageWarning || recovery.warning) && <p role="alert">{storageWarning || recovery.warning}</p>}
            {scopedRecovery.some(item => item.id !== pending?.id) && (
              <div className="callout">
                <h3>Unfinished submissions saved in this browser</h3>
                <p>Only retry IDs and an input fingerprint are stored here. Task text and results stay in the Hub. Recovering a form never queues it automatically.</p>
                {scopedRecovery.filter(item => item.id !== pending?.id).map(saved => (
                  <article key={saved.id}>
                    <p>{tasks.find(item => item.id === saved.taskId)?.title ?? saved.taskId} · {new Date(saved.timestamp).toLocaleString()}</p>
                    <p>Run ID: <code>run-{saved.id}</code></p>
                    <button type="button" className="secondary" disabled={busy || Boolean(pending)} onClick={() => void recover(saved)}>Recover submission</button>{' '}
                    <button type="button" className="secondary" disabled={busy} onClick={() => forget(saved.id)}>Forget saved retry ID</button>
                  </article>
                ))}
              </div>
            )}
            <p>Queue as the configured worker identity, with its existing task permissions, or explicitly prepare it for the selected task. The target agent can be a different active identity. Create a task first if its request is not yet saved.</p>

            <label>
              Task and history
              <select aria-label="Task and history" value={taskId} disabled={busy || Boolean(pending) || Boolean(lockedTaskId)} onChange={event => setTaskId(event.target.value)}>
                <option value="">Select task</option>
                {tasks.map(item => <option key={item.id} value={item.id}>{item.title} · {item.status}</option>)}
              </select>
            </label>

            <label className="plan-type-field">
              Plan type
              <select aria-label="Plan type" value={mode} disabled={busy || Boolean(pending)} onChange={event => setMode(event.target.value as 'planning' | 'workspace')}>
                <option value="planning">Planning advice</option>
                <option value="workspace">Workspace actions and report</option>
              </select>
            </label>

            <div className="filters">
              <label>
                Act as local identity
                <select aria-label="Act as local identity" value={actorId} disabled={busy || Boolean(pending)} onChange={event => selectActor(event.target.value)}>
                  <option value="">Select identity</option>
                  {active.map(identity => <option key={identity.id} value={identity.id}>{identity.display_name}</option>)}
                </select>
              </label>
              <label>
                Target agent
                <select aria-label="Target agent" value={targetId} disabled={busy || Boolean(pending)} onChange={event => setTargetId(event.target.value)}>
                  <option value="">Select target</option>
                  {active.map(identity => <option key={identity.id} value={identity.id}>{identity.display_name}</option>)}
                </select>
              </label>
            </div>

            {!active.length && <p>No active identities found. Select a task and prepare its local planner below.</p>}
            {identityBlock && (
              <p role="status">
                {!workerActorId ? 'The local worker identity is not configured. Review Worker readiness before queueing.' : identityBlock}
              </p>
            )}
            {pending && task && !['queued', 'retrying'].includes(task.status) && (
              <p role="status">
                This task is now {task.status}. Its saved submission cannot queue further work. Inspect runtime history and clear the form after confirming the original outcome.
              </p>
            )}
            {workerActor && actorId !== workerActor.id && (
              <p>
                <button type="button" className="secondary" disabled={busy || Boolean(pending)} onClick={() => selectActor(workerActor.id)}>
                  Use configured worker identity
                </button>
              </p>
            )}
            {task && <blockquote>{task.description}</blockquote>}
            {task && ['under_review', 'failed', 'cancelled', 'completed'].includes(task.status) && (
              <div className="planning-correction">
                {onCorrectTask ? (
                  <button type="button" className="link-button" disabled={busy || Boolean(pending)} onClick={() => onCorrectTask(task.id)}>
                    Revise task input
                  </button>
                ) : (
                  <NewTaskButton key={task.id} source={task} label="Revise task input" disabled={busy || Boolean(pending)} onInspectTask={onInspectTask} onPlanTask={setTaskId} />
                )}{' '}
                to create a linked follow-up, then explicitly prepare and queue its plan. The original result stays in history.
              </div>
            )}

            <div className="planning-action-row">
              <button
                type="button"
                className="secondary"
                disabled={busy || stale || !taskScopeMatches || Boolean(system?.emergencyStop) || Boolean(pending) || !task || !['queued', 'retrying'].includes(task.status)}
                onClick={() => void prepare()}
              >
                Prepare local planner for this task
              </button>
              <button type="button" className="primary" disabled={!canQueue} onClick={() => void queue()}>
                {busy ? 'Submitting…' : pending ? 'Retry same submission' : 'Queue local plan'}
              </button>
              {pending && !busy && (
                <button type="button" className="secondary" onClick={() => forget(pending.id)}>Clear submission form</button>
              )}
            </div>
            <p className="muted">This explicit setup grants runtime permissions for only this task. It preserves existing denials and never grants tools or enables a model.</p>
            {mode === 'planning' && (!pending || pending.budgetProfile === 'direct-v1') && (
              <p className="callout">
                Direct planning: one model request, one attempt, up to 7,500 conservatively bounded tokens including at most 1,536 output tokens. No selection, decomposition, repair or retry model calls. Current native capacity and permissions must still allow dispatch.
              </p>
            )}
            {pending && !busy && (
              <p>Retry reuses the same context and command IDs, including after recovering this form following a reload. Inspect history before starting different work.</p>
            )}
            {message && <p role="status">{message}</p>}
          </section>

          <section className="panel planning-evidence">
            <PlannedWork record={decomposition.record} error={decomposition.error} execution={coordination.record} />
            <CoordinatedWork record={coordination.record} error={coordination.error} />
          </section>

          <RuntimeRunHistory onInspectTask={onInspectTask} />

          <section className="panel planning-results">
            <div className="planning-section-heading"><NavIcon name="approvals" /><h2>Persisted model results</h2></div>
            {!taskId && <p>Select a task to inspect its results.</p>}
            {executions.map(execution => (
              <article className="runtime-result" key={execution.executionId}>
                <h3>{execution.result?.summary ?? 'Execution in progress'}</h3>
                <Status value={execution.stage} />
                <p>{execution.provider ?? 'Provider pending'} · {execution.model ?? 'Model pending'} · {execution.requestCount} request(s)</p>
                <code>{execution.executionId}</code>
                {execution.failureCode && <p role="status">{execution.failureCode}</p>}
                {execution.result && (
                  <>
                    <p style={{ whiteSpace: 'pre-wrap' }}>{execution.result.analysis}</p>
                    <h4>Recommendations</h4>
                    <ul>
                      {execution.result.recommendations.map((item, index) => (
                        <li key={index}><strong>{item.title}</strong> ({item.priority}) — {item.description}</li>
                      ))}
                    </ul>
                    <h4>Risks</h4>
                    <ul>
                      {execution.result.risks.map((item, index) => (
                        <li key={index}><strong>{item.title}</strong> ({item.severity}) — {item.description}<p>Mitigation: {item.mitigation}</p></li>
                      ))}
                    </ul>
                    <h4>Assumptions</h4>
                    <ul>{execution.result.assumptions.map((item, index) => <li key={index}>{item}</li>)}</ul>
                    <h4>Missing information</h4>
                    <ul>{execution.result.missingInformation.map((item, index) => <li key={index}>{item}</li>)}</ul>
                    {execution.result.requiresHumanReview && <p role="status">Human review required; the model cannot approve its own work.</p>}
                  </>
                )}
                {execution.result?.steps && (
                  <ToolExecutionPanel key={`${actorId}:${execution.executionId}:${execution.resultHash}`} execution={execution} />
                )}
              </article>
            ))}
            {taskId && actorId && !runtime.loading && !runtime.error && !executions.length && (
              <p>No persisted model execution for this task yet.</p>
            )}
          </section>

          {actorId && taskId && (mode === 'workspace' || tools.executions.length > 0) && <ToolExecutionHistory />}
        </div>

        {/* Right Worker Readiness & Live Run History Rail */}
        <aside className="plan-right-rail">
          <section className="panel planning-readiness">
            <div className="planning-section-heading"><NavIcon name="provider" /><h2>Worker readiness</h2></div>
            <Status value={worker?.status ?? 'unknown'} />
            <p>
              {!worker ? 'Worker status unavailable' : worker.enabled ? 'Local worker enabled' : 'Worker disabled — enable it using the local setup guide.'} ·{' '}
              {!worker ? 'Provider status unavailable' : worker.providerReady ? 'Provider configured' : 'Provider not configured'}
            </p>
            <div className="worker-identity">
              {workerActor && <AgentAvatar id={workerActor.id} name={workerActor.display_name} size="xs" active={worker?.status === 'healthy'} />}
              <span>Configured worker identity: {workerActor?.display_name ?? workerActorId ?? 'Not configured'}</span>
              {workerActor && <code>{workerActor.id}</code>}
            </div>
            {worker?.reasonCode && <p role="status">{worker.reasonCode}</p>}
            <dl className="details-grid">
              <div><dt>Queued eligible</dt><dd>{worker?.queuedEligibleRuntimeCount ?? '—'}</dd></div>
              <div><dt>Executing</dt><dd>{worker?.activeExecutionCount ?? '—'}</dd></div>
              <div><dt>Completed</dt><dd>{worker?.completedExecutionCount ?? '—'}</dd></div>
              <div><dt>Needs review</dt><dd>{worker?.reviewRequiredCount ?? '—'}</dd></div>
            </dl>
            <details className="planning-setup-details">
              <summary>Local setup details</summary>
              {!workerActorId && identityBlock && <p>{identityBlock}</p>}
              <p>Configure the worker locally and preserve its task-scoped permissions. This page does not enable a worker or model.</p>
            </details>
            <p className="muted">
              Planning produces a proposal. Workspace plans require separate authorization of exact actions and file contents before tools can run. Provider readiness describes configuration; successful inference appears in execution history.
            </p>
          </section>

          <section className="panel plan-guardrails-card" aria-label="Zero-cost and safety guardrails">
            <div className="planning-section-heading"><NavIcon name="shield" /><h2>Execution Guardrails</h2></div>
            <div className="plan-guardrail-list">
              <div><small>Token budget (direct)</small><strong>7,500 cap · 1,536 out</strong></div>
              <div><small>Operating ceiling</small><strong>$0.00 Zero-Cost Active</strong></div>
              <div><small>Workspace actions</small><strong>Explicit exact review</strong></div>
            </div>
          </section>
        </aside>
      </div>
    </motion.div>
  )
}
