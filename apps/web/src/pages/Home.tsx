import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { AnimatePresence, motion } from 'motion/react'
import { GoalComposer } from '../components/GoalComposer'
import { subjectFor } from '../state/projects'
import { NavIcon } from '../components/NavIcon'
import { AgentAvatar } from '../components/AgentAvatar'
import { IntelligenceCore, type IntelligenceState } from '../components/IntelligenceCore'
import { SelectMenu } from '../components/SelectMenu'
import { PlanningOutput } from '../components/PlanningOutput'
import type { SteeringAction } from '../state/workspaceQuestions'
import '../styles/results.css'
import { projectVisual } from '../state/projectVisual'
import { useAppStore } from '../state/AppStore'
import '../styles/home.css'

export function Home() {
  const { goals, tasks, agents, results, approvals, system, connection, error, resyncRequired, demoPulse, action, selectTask, selectAgent, refresh: refreshState } = useAppStore()
  const canOpenAgent = typeof selectAgent === 'function'
  const [subject, setSubject] = useState('')
  const [filter, setFilter] = useState('')
  const [continuingId, setContinuingId] = useState<string | null>(null)
  const [railCollapsed, setRailCollapsed] = useState(false)
  const [artifactPaneOpen, setArtifactPaneOpen] = useState(false)
  const [orbitOpen, setOrbitOpen] = useState(false)
  const [steerBusy, setSteerBusy] = useState(false)
  const [steerFeedback, setSteerFeedback] = useState('')
  const [steerError, setSteerError] = useState('')

  const { refresh } = goals
  const { inspect } = goals.planning
  const { refresh: refreshResults, loadTask } = results

  useEffect(() => { void refresh(); void refreshResults() }, [refresh, refreshResults])

  const selectedTask = tasks.find(task => task.id === goals.selected?.taskId)
  const selectedId = goals.selected?.id
  const plannedTask = goals.selected?.planning ? goals.selected.taskId : undefined
  const updatedAt = selectedTask?.updatedAt

  useEffect(() => { if (plannedTask && results.actorId) void loadTask(plannedTask) }, [plannedTask, updatedAt, results.actorId, loadTask])
  useEffect(() => { if (plannedTask && selectedId) void inspect(selectedId) }, [plannedTask, selectedId, updatedAt, inspect])

  const admission = selectedId ? goals.planning.admissions[selectedId] : undefined
  const execution = plannedTask ? results.taskExecutions[plannedTask]?.find(item => item.result) : undefined
  const linkedApprovals = selectedTask ? approvals.filter(item => item.taskId === selectedTask.id && item.status === 'pending') : []
  const stale = Boolean(error || resyncRequired || connection !== 'connected')
  const steeringDisabled = Boolean(import.meta.env?.VITE_SHOWCASE || stale || !system || system.emergencyStop || steerBusy)

  const handleSteerTask = async (steering: SteeringAction) => {
    if (!selectedTask || steeringDisabled) return
    if (steering === 'cancel' && !window.confirm(`Cancel task "${selectedTask.title}"? Preserved history remains intact.`)) return
    setSteerBusy(true)
    setSteerFeedback('')
    setSteerError('')
    try {
      await action(`/api/tasks/${encodeURIComponent(selectedTask.id)}/${steering}`)
      setSteerFeedback(`Task ${steering} request acknowledged.`)
    } catch (caught) {
      setSteerError(caught instanceof Error ? caught.message : `Could not ${steering} task.`)
    } finally {
      setSteerBusy(false)
    }
  }

  const status = !goals.selected?.planning
    ? 'Saved draft'
    : selectedTask?.status === 'under_review'
      ? 'Awaiting your review'
      : selectedTask?.status === 'completed'
        ? 'Accepted planning output'
        : selectedTask?.status?.replaceAll('_', ' ') ?? 'Planning request saved'

  const projectByTask = new Map(tasks.map(task => [task.id, task.projectId]))
  const conversations = goals.items.map(goal => {
    const content = goal.messages.map(message => message.content).join(' ')
    return { goal, content, topic: subjectFor(content), projectId: projectByTask.get(goal.taskId) }
  })
  const topics = [...new Set(conversations.map(item => item.topic))].sort()
  const topicOptions = [
    { value: '', label: 'All topics', icon: 'activity' },
    ...topics.map(topic => ({ value: topic, label: topic, icon: 'folder' })),
    ...(subject && !topics.includes(subject) ? [{ value: subject, label: subject, icon: 'folder' }] : []),
  ]
  const visible = conversations.filter(({ goal, content, topic, projectId }) =>
    (!subject || topic === subject) && [goal.title, content, topic, projectId]
      .join(' ').toLowerCase().includes(filter.trim().toLowerCase()))

  const taskStatus = selectedTask?.status
  const isBlocked = Boolean(admission?.errorCode || taskStatus === 'failed' || taskStatus === 'cancelled')
  const stageSaved = 'step-done'
  const stagePlanned = !goals.selected?.planning
    ? ''
    : isBlocked
      ? 'step-blocked'
      : taskStatus === 'completed' || taskStatus === 'under_review' || admission?.state === 'admitted' || taskStatus === 'in_progress'
        ? 'step-done'
        : 'step-active'
  const stageReview = taskStatus === 'completed'
    ? 'step-done'
    : taskStatus === 'under_review' || linkedApprovals.length > 0 || taskStatus === 'waiting_for_approval'
      ? 'step-active'
      : ''
  const stageComplete = taskStatus === 'completed' ? 'step-done' : isBlocked ? 'step-blocked' : ''

  const showArtifactPane = Boolean(artifactPaneOpen && execution?.result)
  const showOrbitPane = Boolean(orbitOpen && !showArtifactPane)

  const toggleOrbit = () => {
    setOrbitOpen(current => {
      const next = !current
      if (next) setArtifactPaneOpen(false)
      return next
    })
  }

  const activeTasks = (tasks ?? []).filter(t => ['in_progress', 'planning', 'assigned', 'retrying'].includes(t.status))
  const pendingApprovals = (approvals ?? []).filter(a => a.status === 'pending')
  const primaryAssignedId = selectedTask?.assignedAgentIds?.[0]
  const assignedAgent = primaryAssignedId ? (agents ?? []).find(a => a.id === primaryAssignedId) : undefined
  const orbState: IntelligenceState = system?.emergencyStop
    ? 'stopped'
    : (stale && !import.meta.env?.VITE_SHOWCASE)
      ? 'warning'
      : (activeTasks.length > 0 && (!import.meta.env?.VITE_SHOWCASE || Boolean(demoPulse)))
        ? 'active'
        : 'idle'

  const canPause = Boolean(selectedTask && ['in_progress', 'planning', 'assigned', 'queued'].includes(selectedTask.status))
  const canResume = selectedTask?.status === 'paused'
  const canRetry = selectedTask?.status === 'failed'
  const canCancel = Boolean(selectedTask && !['completed', 'cancelled', 'failed'].includes(selectedTask.status))

  return (
    <div className={`chat-shell${railCollapsed ? ' chat-rail-collapsed' : ''}${showArtifactPane ? ' chat-artifact-open' : ''}${showOrbitPane ? ' chat-orbit-open' : ''}`}>
      {!railCollapsed && (
        <aside className="chat-rail recent-conversations" aria-labelledby="recent-goals-heading">
          <div className="chat-rail-top">
            <button
              type="button"
              className="secondary chat-rail-new"
              aria-label="Start new conversation"
              onClick={() => { goals.newConversation(); setContinuingId(null); setArtifactPaneOpen(false); setSteerFeedback(''); setSteerError('') }}
            >
              <NavIcon name="plus" />New conversation
            </button>
            <button
              type="button"
              className="ghost"
              aria-label="Hide conversation sidebar"
              title="Hide conversation sidebar"
              onClick={() => setRailCollapsed(true)}
            >
              <NavIcon name="collapse" />
            </button>
          </div>

          {goals.items.length > 0 && (
            <div className="chat-rail-controls">
              <input
                type="search"
                aria-label="Filter conversations"
                placeholder="Search threads…"
                value={filter}
                onChange={event => setFilter(event.target.value)}
              />
              <SelectMenu
                ariaLabel="Filter by suggested topic"
                value={subject}
                options={topicOptions}
                onChange={setSubject}
              />
            </div>
          )}

          <div className="chat-rail-heading">
            <h2 id="recent-goals-heading">Recent conversations</h2>
            <button
              type="button"
              className="link-button"
              disabled={goals.loading}
              onClick={() => void goals.refresh()}
            >
              {goals.loading ? 'Loading…' : 'Refresh'}
            </button>
          </div>

          {goals.historyError && <p role="alert">{goals.historyError}</p>}
          {!goals.loading && !goals.items.length && !goals.historyError && (
            <div className="conversation-empty">
              <NavIcon name="activity" />
              <p>Your saved requests will appear here.</p>
            </div>
          )}
          {(filter || subject) && !visible.length && <p className="muted" style={{ fontSize: '0.8rem' }}>No matches in loaded conversations.</p>}

          <ul className="chat-rail-list">
            {visible.map(({ goal, topic, projectId }) => (
              <li key={goal.id}>
                <button
                  aria-current={goal.id === goals.selected?.id ? 'true' : undefined}
                  onClick={() => {
                    setContinuingId(null)
                    setSteerFeedback('')
                    setSteerError('')
                    void goals.open(goal.id)
                  }}
                >
                  <span className="chat-rail-item-body">
                    <strong>{goal.title}</strong>
                    <span className="chat-rail-item-meta">
                      {projectId && (
                        <span className="chat-topic-pill">
                          <span
                            className="chat-project-dot"
                            style={{ background: projectVisual(projectId).color }}
                            aria-hidden="true"
                          />
                          {projectId}
                        </span>
                      )}
                      <span>{topic}</span>
                      <span>· {goal.planning ? 'Planning' : 'Draft'}</span>
                    </span>
                  </span>
                  <time dateTime={goal.createdAt}>{new Date(goal.createdAt).toLocaleDateString()}</time>
                </button>
              </li>
            ))}
          </ul>

          {goals.hasOlder && (
            <button
              type="button"
              className="secondary"
              disabled={goals.loading || goals.busy}
              onClick={() => void goals.loadOlder()}
            >
              Load older conversations
            </button>
          )}
        </aside>
      )}

      <div className={`chat-stage ${goals.selected ? 'chat-stage--active' : 'chat-stage--welcome'}`}>
        {railCollapsed && (
          <div className="chat-stage-toolbar">
            <button type="button" className="secondary" onClick={() => setRailCollapsed(false)}>
              <NavIcon name="activity" />Conversations ({conversations.length})
            </button>
            {!goals.selected && (
              <button
                type="button"
                className="secondary"
                onClick={() => { goals.newConversation(); setContinuingId(null); setArtifactPaneOpen(false) }}
              >
                <NavIcon name="plus" />New conversation
              </button>
            )}
          </div>
        )}

        {!goals.selected ? (
          <div className="chat-welcome-inner">
            <GoalComposer
              key="new"
              continuingId={continuingId}
              cancelFollowUp={() => setContinuingId(null)}
              orbitOpen={showOrbitPane}
              onToggleOrbit={toggleOrbit}
            />
          </div>
        ) : (
          <>
            <div className="chat-thread-bar">
              <div className="chat-thread-title">
                <h2 id="conversation-heading">{goals.selected.title}</h2>
                <div className="chat-thread-badges">
                  <span className="draft-badge">{status}</span>
                  <span>{subjectFor(goals.selected.messages.map(m => m.content).join(' '))}</span>
                  {selectedTask?.projectId && (
                    <Link to={'/projects?id=' + encodeURIComponent(selectedTask.projectId)}>
                      Open project · {selectedTask.projectId}
                    </Link>
                  )}
                </div>
              </div>
              <div className="chat-thread-actions">
                <button
                  type="button"
                  className="secondary"
                  aria-pressed={showOrbitPane}
                  onClick={toggleOrbit}
                >
                  <NavIcon name="activity" />Active Orbit
                </button>
                <button
                  type="button"
                  className="secondary"
                  onClick={() => { goals.newConversation(); setContinuingId(null); setArtifactPaneOpen(false) }}
                >
                  New conversation
                </button>
              </div>
            </div>

            <div className="chat-scroll-region">
              <section className="chat-stream" aria-labelledby="conversation-heading">
                {goals.selected.historyTruncated && (
                  <p className="muted" style={{ fontSize: '0.82rem', margin: 0 }}>
                    Showing the eight most recent earlier requests. Open an earlier request to continue browsing its history.
                  </p>
                )}

                {goals.selected.previousGoals?.map(previous => (
                  <article className="chat-turn-earlier" key={previous.id}>
                    <div>
                      <span>Earlier request</span>
                      <p>{previous.request}</p>
                    </div>
                    <button
                      type="button"
                      className="link-button"
                      onClick={() => { setContinuingId(null); void goals.open(previous.id) }}
                    >
                      Open earlier request
                    </button>
                  </article>
                ))}

                {goals.selected.messages.map(message => (
                  <motion.div
                    key={message.id}
                    initial={{ opacity: 0.88, y: 4 }}
                    animate={{ opacity: 1, y: 0 }}
                    transition={{ duration: 0.12 }}
                    className="chat-turn chat-turn-user"
                  >
                    <article className="chat-bubble-user">
                      <div className="chat-turn-meta">
                        <span>You</span>
                        <time dateTime={message.createdAt}>{new Date(message.createdAt).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}</time>
                      </div>
                      <p>{message.content}</p>
                    </article>
                  </motion.div>
                ))}

                <motion.article
                  key={`card-${goals.selected.id}`}
                  initial={{ opacity: 0.9, y: 4 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ duration: 0.12 }}
                  className="chat-assistant-card"
                  aria-label="Jarvis workspace status"
                >
                  <div className="chat-assistant-head">
                    <div className="chat-assistant-who">
                      <span className="chat-assistant-avatar" aria-hidden="true"><NavIcon name="sparkles" /></span>
                      <div>
                        <div className="chat-assistant-title-row">
                          <h3>Request preserved</h3>
                          <span className="chat-ai-os-badge">AI OS</span>
                          {assignedAgent && (
                            canOpenAgent ? (
                              <button
                                type="button"
                                className="chat-assigned-agent-pill"
                                onClick={() => selectAgent(assignedAgent.id)}
                                title={`Inspect agent ${assignedAgent.name}`}
                                style={{ cursor: 'pointer', color: 'inherit' }}
                              >
                                <AgentAvatar
                                  id={assignedAgent.id}
                                  name={assignedAgent.name}
                                  size="xs"
                                  active={taskStatus === 'in_progress'}
                                />
                                <span>{assignedAgent.name}</span>
                              </button>
                            ) : (
                              <span className="chat-assigned-agent-pill">
                                <AgentAvatar
                                  id={assignedAgent.id}
                                  name={assignedAgent.name}
                                  size="xs"
                                  active={taskStatus === 'in_progress'}
                                />
                                <span>{assignedAgent.name}</span>
                              </span>
                            )
                          )}
                        </div>
                        <p>
                          {goals.selected.planning
                            ? 'One linked task and its captured planning scope hold this request.'
                            : 'One linked task holds this draft. Saving it did not start a model request.'}
                        </p>
                      </div>
                    </div>
                    <button
                      type="button"
                      className="secondary"
                      onClick={() => selectTask(goals.selected!.taskId)}
                    >
                      Open linked task<NavIcon name="next" />
                    </button>
                  </div>

                  <div className="execution-stepper execution-pipeline" aria-label="Execution progress">
                    <div className={`execution-step ${stageSaved}`}>
                      <span className="pipeline-node" aria-hidden="true">1</span>
                      <strong>1. Preserved</strong>
                      <span>{selectedTask ? 'Task recorded' : 'Saved'}</span>
                    </div>
                    <div className={`execution-step ${stagePlanned}`}>
                      <span className="pipeline-node" aria-hidden="true">2</span>
                      <strong>2. Planning</strong>
                      <span>{!goals.selected.planning ? 'Draft only' : admission?.state ? admission.state.replaceAll('_', ' ') : 'Queued'}</span>
                    </div>
                    <div className={`execution-step ${stageReview}`}>
                      <span className="pipeline-node" aria-hidden="true">3</span>
                      <strong>3. Review</strong>
                      <span>{linkedApprovals.length ? `${linkedApprovals.length} pending approval` : taskStatus === 'under_review' ? 'Output ready' : 'Pending'}</span>
                    </div>
                    <div className={`execution-step ${stageComplete}`}>
                      <span className="pipeline-node" aria-hidden="true">4</span>
                      <strong>4. Outcome</strong>
                      <span>{taskStatus ? taskStatus.replaceAll('_', ' ') : 'Pending'}</span>
                    </div>
                  </div>

                  {selectedTask && (
                    <p className="muted" style={{ margin: 0, fontSize: '0.84rem' }}>
                      Task status: {selectedTask.status.replaceAll('_', ' ')} · {selectedTask.statusMessage}
                    </p>
                  )}

                  {linkedApprovals.map(approval => (
                    <div className="chat-inline-approval" key={approval.id}>
                      <div>
                        <strong>Pending approval · {approval.title} ({approval.riskLevel} risk)</strong>
                        <small>{approval.description}</small>
                      </div>
                      <Link className="secondary" to={`/approvals?id=${encodeURIComponent(approval.id)}`}>Review in Approvals →</Link>
                    </div>
                  ))}

                  <div className="chat-inline-actions">
                    <button
                      type="button"
                      className="secondary"
                      disabled={goals.busy || Boolean(goals.pending)}
                      onClick={() => {
                        setContinuingId(goals.selected!.id)
                        document.getElementById('goal-request')?.focus()
                      }}
                    >
                      Follow up on this request
                    </button>
                    {plannedTask && (
                      <>
                        <button
                          type="button"
                          className="secondary"
                          onClick={() => {
                            void refreshState()
                            void inspect(goals.selected!.id)
                            if (results.actorId) void loadTask(plannedTask)
                          }}
                        >
                          Refresh saved work
                        </button>
                        {admission && ['not_admitted', 'created', 'blocked'].includes(admission.state) && (
                          <button
                            type="button"
                            className="secondary"
                            disabled={goals.planning.busy}
                            onClick={() => void goals.planning.retry(goals.selected!.id)}
                          >
                            Retry captured planning admission
                          </button>
                        )}
                        {execution?.result && (
                          <button
                            type="button"
                            className="secondary"
                            aria-pressed={showArtifactPane}
                            onClick={() => {
                              setArtifactPaneOpen(value => {
                                const next = !value
                                if (next) setOrbitOpen(false)
                                return next
                              })
                            }}
                          >
                            <NavIcon name="file" />{showArtifactPane ? 'Hide split viewer' : 'Open split viewer'}
                          </button>
                        )}
                        <Link className="secondary" to="/inbox">Open Inbox →</Link>
                      </>
                    )}
                  </div>

                  {selectedTask && (canPause || canResume || canRetry || canCancel) && (
                    <div className="chat-steering-bar" aria-label="Task steering controls">
                      <span className="chat-steering-label">Task steering:</span>
                      {canPause && (
                        <button type="button" className="secondary" disabled={steeringDisabled} onClick={() => void handleSteerTask('pause')}>
                          Pause
                        </button>
                      )}
                      {canResume && (
                        <button type="button" className="secondary" disabled={steeringDisabled} onClick={() => void handleSteerTask('resume')}>
                          Resume
                        </button>
                      )}
                      {canRetry && (
                        <button type="button" className="secondary" disabled={steeringDisabled} onClick={() => void handleSteerTask('retry')}>
                          Retry
                        </button>
                      )}
                      {canCancel && (
                        <button type="button" className="secondary danger-button" disabled={steeringDisabled} onClick={() => void handleSteerTask('cancel')}>
                          Cancel
                        </button>
                      )}
                    </div>
                  )}

                  {steerFeedback && <p role="status" style={{ margin: 0, fontSize: '0.82rem', color: 'var(--success)' }}>{steerFeedback}</p>}
                  {steerError && <p role="alert" style={{ margin: 0, fontSize: '0.82rem', color: 'var(--danger)' }}>{steerError}</p>}

                  {plannedTask && (
                    <div className="home-saved-output" aria-label="Saved goal work">
                      {admission?.errorCode && (
                        <p role="alert" style={{ color: 'var(--danger)', margin: 0 }}>
                          Planning is blocked: {admission.errorCode.replaceAll('_', ' ')}. The saved request remains available.
                        </p>
                      )}
                      {!results.actorId && selectedTask?.result && (
                        <section className="reviewer-setup">
                          <h3>Saved output is ready</h3>
                          <p>Enable the separate local reviewer to read and decide saved results. This does not grant execution permission.</p>
                          <button type="button" className="secondary" disabled={results.busy} onClick={() => void results.setup()}>
                            Enable local result review
                          </button>
                        </section>
                      )}
                      {results.error && <p role="alert">{results.error}</p>}
                      {execution?.result && (
                        <>
                          <h3 style={{ margin: 0, fontSize: '0.96rem' }}>Saved planning output</h3>
                          <PlanningOutput result={execution.result} />
                          <div className="result-actions">
                            <Link to="/inbox">{selectedTask?.status === 'under_review' ? 'Review this output in Inbox →' : 'Open review history →'}</Link>
                            {selectedTask?.status === 'completed' && <Link to="/library">Open accepted output in Library →</Link>}
                          </div>
                        </>
                      )}
                    </div>
                  )}

                  <details className="chat-provenance-details">
                    <summary>Technical &amp; provenance details</summary>
                    <dl className="chat-provenance-grid">
                      <div><dt>Conversation ID</dt><dd>{goals.selected.conversationId}</dd></div>
                      <div><dt>Task ID</dt><dd>{goals.selected.taskId}</dd></div>
                      {admission && <div><dt>Native state</dt><dd>{admission.state.replaceAll('_', ' ')}</dd></div>}
                      {execution?.model && <div><dt>Model / Provider</dt><dd>{execution.provider ?? '—'} · {execution.model}</dd></div>}
                    </dl>
                  </details>
                </motion.article>
              </section>
            </div>

            <div className="chat-composer-dock">
              <GoalComposer
                key={selectedId ?? 'new'}
                continuingId={continuingId}
                cancelFollowUp={() => setContinuingId(null)}
                onSteerTask={handleSteerTask}
              />
            </div>
          </>
        )}
      </div>

      <AnimatePresence>
        {showOrbitPane && (
          <motion.aside
            key="active-orbit"
            initial={{ opacity: 0, x: 24 }}
            animate={{ opacity: 1, x: 0 }}
            exit={{ opacity: 0, x: 24 }}
            transition={{ duration: 0.2, ease: 'easeOut' }}
            className="chat-orbit-pane"
            aria-label="Active Orbit operations drawer"
          >
            <div className="chat-orbit-head">
              <div>
                <h3>Active Orbit</h3>
                <span className="chat-orbit-badge">
                  {import.meta.env?.VITE_SHOWCASE && demoPulse
                    ? 'Showcase live'
                    : `${activeTasks.length} active`}
                </span>
              </div>
              <button type="button" className="ghost" aria-label="Close Active Orbit" onClick={() => setOrbitOpen(false)}>
                <NavIcon name="close" />
              </button>
            </div>

            <div className="chat-orbit-core-panel">
              <IntelligenceCore state={orbState} activeAgents={activeTasks.length} size="sm" />
              <p className="chat-orbit-caption">
                {(agents ?? []).length} operators · {pendingApprovals.length} approval gate{pendingApprovals.length === 1 ? '' : 's'}
              </p>
            </div>

            <div className="chat-orbit-section">
              <div className="chat-orbit-section-head">
                <h4>Active work</h4>
                <Link to="/tasks">All tasks →</Link>
              </div>
              <div className="chat-orbit-list">
                {(activeTasks.length ? activeTasks : (tasks ?? []).filter(t => t.status === 'under_review')).slice(0, 4).map(task => {
                  const ownerId = task.assignedAgentIds?.[0] ?? 'jarvis'
                  const owner = (agents ?? []).find(a => a.id === ownerId)
                  const pct = Math.max(0, Math.min(100, Math.round(task.progress ?? 0)))
                  return (
                    <button
                      type="button"
                      key={task.id}
                      className="chat-orbit-task"
                      onClick={() => selectTask(task.id)}
                    >
                      <div className="chat-orbit-task-top">
                        <AgentAvatar id={ownerId} name={owner?.name ?? ownerId} size="xs" active={task.status === 'in_progress'} />
                        <span className="chat-orbit-task-title">{task.title}</span>
                        <span className="chat-orbit-task-pct">{pct}%</span>
                      </div>
                      <div className="chat-orbit-progress" aria-hidden="true">
                        <span style={{ width: `${Math.max(8, pct)}%` }} />
                      </div>
                    </button>
                  )
                })}
                {!activeTasks.length && !(tasks ?? []).some(t => t.status === 'under_review') && (
                  <p className="muted" style={{ margin: 0, fontSize: '0.78rem' }}>No tasks currently executing.</p>
                )}
              </div>
            </div>

            {(results?.items?.length ?? 0) > 0 && (
              <div className="chat-orbit-approval">
                <div>
                  <strong>{results.items.length} output review{results.items.length === 1 ? '' : 's'} ready</strong>
                  <p>{results.items[0]?.taskTitle}</p>
                </div>
                <Link className="secondary" to={`/inbox?exec=${encodeURIComponent(results.items[0]!.execution.executionId)}`}>
                  Review in Inbox →
                </Link>
              </div>
            )}

            {pendingApprovals.length > 0 && (
              <div className="chat-orbit-approval">
                <div>
                  <strong>{pendingApprovals.length} pending approval{pendingApprovals.length === 1 ? '' : 's'}</strong>
                  <p>{pendingApprovals[0]?.title}</p>
                </div>
                <Link className="secondary" to={`/approvals?id=${encodeURIComponent(pendingApprovals[0]!.id)}`}>Review gates →</Link>
              </div>
            )}

            <Link to="/system" className="chat-orbit-footer">
              <span className={`pulse-dot ${system?.emergencyStop ? 'stopped' : 'active'}`} aria-hidden="true" />
              <span>{system?.emergencyStop ? 'Emergency stop active' : system?.status === 'healthy' ? 'System nominal · Runtime healthy' : 'Inspect system health'}</span>
              <NavIcon name="next" />
            </Link>
          </motion.aside>
        )}
      </AnimatePresence>

      {showArtifactPane && execution?.result && (
        <aside className="chat-artifact-pane" aria-label="Artifact output viewer">
          <div className="chat-artifact-head">
            <h3>Output Inspector</h3>
            <button type="button" className="ghost" aria-label="Close split viewer" onClick={() => setArtifactPaneOpen(false)}>
              <NavIcon name="close" />
            </button>
          </div>
          <PlanningOutput result={execution.result} />
        </aside>
      )}
    </div>
  )
}
