import { useEffect, useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { Maximize2, Minimize2 } from 'lucide-react'
import { AnimatePresence, motion } from 'motion/react'
import { AgentAvatar } from '../components/AgentAvatar'
import { ConversationMemoryScope } from '../components/ConversationMemoryScope'
import { GoalComposer, type ProactiveSignal } from '../components/GoalComposer'
import { HomeAcceptedWork } from '../components/HomeAcceptedWork'
import { HomeDocumentAnswer } from '../components/HomeDocumentAnswer'
import { HomeAtmosphereCanvas } from '../components/HomeAtmosphereCanvas'
import { IntelligenceCore, type IntelligenceState } from '../components/IntelligenceCore'
import { NavIcon } from '../components/NavIcon'
import { PersonalMemoryRecord } from '../components/PersonalMemoryRecord'
import { PlanningOutput } from '../components/PlanningOutput'
import { SelectMenu } from '../components/SelectMenu'
import { useAppStore } from '../state/AppStore'
import { readHomePrefs } from '../state/homePreferences'
import type { MemoryTurnSource } from '../state/personalMemory'
import { subjectFor } from '../state/projects'
import { projectTitle, projectVisual } from '../state/projectVisual'
import { isSeededGoal } from '../state/goalProvenance'
import { matchesQuestion, recordedCompletions, taskLabel, type SteeringAction } from '../state/workspaceQuestions'
import '../styles/results.css'
import '../styles/home.css'

const ORB_STATE_LABELS: Record<Exclude<IntelligenceState, 'active'>, string> = {
  idle: 'Standby · Nominal',
  listening: 'Listening…',
  thinking: 'Processing…',
  responding: 'Responding',
  working: 'Ecosystem Active',
  alerting: 'Attention Ready',
  success: 'Task marked complete',
  warning: 'Sync Caution',
  blocked: 'Execution Blocked',
  stopped: 'Emergency Stop',
  offline: 'Offline · Unavailable',
}

export function Home() {
  const navigate = useNavigate()
  const {
    goals,
    chat,
    tasks = [],
    agents = [],
    results,
    approvals = [],
    system,
    connection,
    error,
    resyncRequired,
    lastSync,
    syncRevision,
    demoPulse,
    action,
    selectedAgentId,
    selectedTaskId,
    selectTask,
    selectAgent,
    refresh: refreshState,
  } = useAppStore()
  const canOpenAgent = typeof selectAgent === 'function'

  const initialPrefs = readHomePrefs()
  const motionLevel = initialPrefs.motionLevel
  const [memoryThreadId, setMemoryThreadId] = useState<string | null>(null)
  const [memorySource, setMemorySource] = useState<MemoryTurnSource | null>(null)
  const [savedMemoryTurnId, setSavedMemoryTurnId] = useState<string | null>(null)
  const [subject, setSubject] = useState('')
  const [filter, setFilter] = useState('')
  const [continuingId, setContinuingId] = useState<string | null>(null)
  const [railCollapsed, setRailCollapsed] = useState<boolean>(() => initialPrefs.defaultRailCollapsed)
  const [artifactPaneOpen, setArtifactPaneOpen] = useState(false)
  const [orbitOpen, setOrbitOpen] = useState(false)
  const [immersiveMode, setImmersiveMode] = useState(false)
  const [composerTyping, setComposerTyping] = useState(false)
  const [composerBusy, setComposerBusy] = useState(false)
  const [composerAnswered, setComposerAnswered] = useState(false)
  const [externalQuery, setExternalQuery] = useState<{ id: number; text: string } | null>(null)
  const [steerBusy, setSteerBusy] = useState(false)
  const [steerFeedback, setSteerFeedback] = useState('')
  const [steerError, setSteerError] = useState('')
  const [acceptedWork, setAcceptedWork] = useState<{ conversationId: string; actorId: string } | null>(null)
  const [companionTime, setCompanionTime] = useState(() =>
    new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
  )
  const enteredFullscreenRef = useRef(false)

  const { refresh } = goals
  const refreshChats = chat?.refresh
  const chatThread = chat?.selected
  const memoryProjects = [...new Set(tasks.flatMap(task => task.projectId ? [task.projectId] : []))]
    .sort().map(id => ({ id, title: projectTitle(id) }))
  if (memorySource && memorySource.conversationId !== chatThread?.id) setMemorySource(null)
  const acceptedWorkScope = results.reviewerScope
  if (acceptedWork && (acceptedWork.conversationId !== chatThread?.id || acceptedWork.actorId !== acceptedWorkScope?.actorId)) {
    setAcceptedWork(null)
  }
  const hasThread = Boolean(goals.selected || chatThread)
  const chatTail = useRef<HTMLDivElement>(null)
  const finalTurn = chatThread?.turns.at(-1)?.id
  useEffect(() => { chatTail.current?.scrollIntoView?.({ block: 'end' }) }, [finalTurn])
  const { inspect } = goals.planning
  const { refresh: refreshResults, loadTask } = results

  useEffect(() => {
    void refresh()
    if (!import.meta.env?.VITE_SHOWCASE) void refreshChats?.()
  }, [refresh, refreshChats])

  useEffect(() => {
    void refreshResults()
  }, [lastSync, syncRevision, refreshResults])

  useEffect(() => {
    document.documentElement.dataset.homeImmersive = immersiveMode ? 'true' : 'false'
    if (immersiveMode) {
      if (typeof document.fullscreenElement === 'undefined' || !document.fullscreenElement) {
        const req = document.documentElement.requestFullscreen?.()
        if (req && typeof req.then === 'function') {
          req.then(() => { enteredFullscreenRef.current = true }).catch(() => { enteredFullscreenRef.current = false })
        }
      }
    } else if (enteredFullscreenRef.current && document.fullscreenElement) {
      enteredFullscreenRef.current = false
      document.exitFullscreen?.().catch(() => undefined)
    }
    return () => {
      delete document.documentElement.dataset.homeImmersive
    }
  }, [immersiveMode])

  useEffect(() => {
    if (!immersiveMode) return
    const tickClock = () => setCompanionTime(new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }))
    tickClock()
    const timer = window.setInterval(tickClock, 30_000)
    const onFsChange = () => {
      if (!document.fullscreenElement && enteredFullscreenRef.current) {
        enteredFullscreenRef.current = false
        setImmersiveMode(false)
      }
    }
    document.addEventListener('fullscreenchange', onFsChange)
    return () => {
      window.clearInterval(timer)
      document.removeEventListener('fullscreenchange', onFsChange)
    }
  }, [immersiveMode])

  useEffect(() => {
    if (!immersiveMode) return
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return
      const otherDialog = document.querySelector('dialog[open], [role="dialog"]')
      if (selectedTaskId || selectedAgentId || otherDialog) return
      setImmersiveMode(false)
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [immersiveMode, selectedTaskId, selectedAgentId])

  const selectedTask = tasks.find(task => task.id === goals.selected?.taskId)
  const selectedId = goals.selected?.id
  const plannedTask = goals.selected?.planning ? goals.selected.taskId : undefined
  const taskReadError = plannedTask ? results.taskErrors?.[plannedTask] ?? '' : ''
  const updatedAt = selectedTask?.updatedAt

  useEffect(() => {
    if (plannedTask && !taskReadError && results.actorId && !results.loading && results.loaded !== false) void loadTask(plannedTask)
  }, [plannedTask, taskReadError, updatedAt, results.actorId, results.loading, results.loaded, loadTask])

  useEffect(() => {
    if (plannedTask && selectedId) void inspect(selectedId)
  }, [plannedTask, selectedId, updatedAt, inspect])

  const admission = selectedId ? goals.planning.admissions[selectedId] : undefined
  const execution = plannedTask && !taskReadError && results.actorId && !results.loading && !results.error && results.loaded !== false ? results.taskExecutions[plannedTask]?.find(item => item.result) : undefined
  const linkedApprovals = selectedTask ? approvals.filter(item => item.taskId === selectedTask.id && item.status === 'pending') : []
  const isShowcase = Boolean(import.meta.env?.VITE_SHOWCASE)
  const stale = Boolean(error || resyncRequired || connection !== 'connected')
  const steeringDisabled = Boolean(isShowcase || stale || !system || system.emergencyStop || steerBusy)

  const handleSteerTask = async (steering: SteeringAction) => {
    if (!selectedTask || steeringDisabled) return
    if (steering === 'cancel' && !window.confirm(`Cancel task "${taskLabel(selectedTask.title)}"? Preserved history remains intact.`)) return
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
  const chatItems = chat?.items ?? []
  const visibleChats = chatItems.filter(item =>
    (!subject || subject === 'Conversation') && item.title.toLowerCase().includes(filter.trim().toLowerCase()))
  const topics = [...new Set([...conversations.map(item => item.topic), ...(chatItems.length ? ['Conversation'] : [])])].sort()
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

  const showArtifactPane = Boolean(artifactPaneOpen && execution?.result && !immersiveMode)
  const showOrbitPane = Boolean(orbitOpen && !showArtifactPane && !immersiveMode)

  const toggleOrbit = () => {
    setOrbitOpen(current => {
      const next = !current
      if (next) setArtifactPaneOpen(false)
      return next
    })
  }

  const visibleTask = (id: string) => isShowcase || !isSeededGoal(id)
  const work = tasks.filter(task => visibleTask(task.id))
  const activeTasks = work.filter(task => matchesQuestion(task, 'active'))
  const pendingApprovals = approvals.filter(a => a.status === 'pending' && visibleTask(a.taskId))
  const reviewItems = (results?.loading || results?.error || results?.loaded === false || !results?.actorId ? [] : results.items).filter(item => visibleTask(item.execution.taskId))
  const attentionTask = work.find(t => t.status === 'failed' || matchesQuestion(t, 'blocked'))
  const recentCompleted = recordedCompletions(work)[0]
  const primaryAssignedId = selectedTask?.assignedAgentIds?.[0]
  const assignedAgent = primaryAssignedId ? agents.find(a => a.id === primaryAssignedId) : undefined

  const canPause = Boolean(selectedTask && ['in_progress', 'planning', 'assigned', 'queued'].includes(selectedTask.status))
  const canResume = selectedTask?.status === 'paused'
  const canRetry = selectedTask?.status === 'failed'
  const canCancel = Boolean(selectedTask && !['completed', 'cancelled', 'failed'].includes(selectedTask.status))

  const canonicalOrbState: Exclude<IntelligenceState, 'active'> = system?.emergencyStop
    ? 'stopped'
    : (connection !== 'connected' && !isShowcase)
      ? 'offline'
      : (stale && !isShowcase)
        ? 'warning'
        : isBlocked
          ? 'blocked'
          : composerBusy || chat?.busy || steerBusy || goals.busy
            ? 'thinking'
            : composerTyping
              ? 'listening'
              : composerAnswered || Boolean(chatThread) || Boolean(execution?.result && goals.selected)
                ? 'responding'
                : (activeTasks.length > 0 && (!isShowcase || Boolean(demoPulse)))
                  ? 'working'
                  : pendingApprovals.length > 0 || reviewItems.length > 0
                    ? 'alerting'
                    : selectedTask?.status === 'completed'
                      ? 'success'
                      : 'idle'

  let proactiveSignal: ProactiveSignal | null = null
  if (reviewItems.length > 0) {
    const firstExec = reviewItems[0]!
    proactiveSignal = {
      tone: 'review',
      label: `${reviewItems.length} output${reviewItems.length === 1 ? '' : 's'} awaiting review`,
      detail: taskLabel(firstExec.taskTitle),
      actionLabel: 'Review in Inbox',
      onAction: () => navigate(`/inbox?exec=${encodeURIComponent(firstExec.execution.executionId)}`),
    }
  } else if (pendingApprovals.length > 0) {
    const firstApproval = pendingApprovals[0]!
    proactiveSignal = {
      tone: 'approval',
      label: `${pendingApprovals.length} approval gate${pendingApprovals.length === 1 ? '' : 's'}`,
      detail: taskLabel(firstApproval.title),
      actionLabel: 'Review gates',
      onAction: () => navigate(`/approvals?id=${encodeURIComponent(firstApproval.id)}`),
    }
  } else if (attentionTask) {
    proactiveSignal = {
      tone: 'warning',
      label: 'Attention needed',
      detail: taskLabel(attentionTask.title),
      actionLabel: 'Inspect task',
      onAction: () => selectTask(attentionTask.id),
    }
  } else if (activeTasks.length > 0) {
    proactiveSignal = {
      tone: 'info',
      label: `${activeTasks.length} active task record${activeTasks.length === 1 ? '' : 's'}`,
      detail: taskLabel(activeTasks[0]!.title),
      actionLabel: 'Open Orbit',
      onAction: () => setOrbitOpen(true),
    }
  } else if (recentCompleted) {
    proactiveSignal = {
      tone: 'success',
      label: isShowcase ? 'Demo task completion' : 'Latest recorded task completion',
      detail: taskLabel(recentCompleted.title),
      actionLabel: 'Inspect',
      onAction: () => selectTask(recentCompleted.id),
    }
  }

  const showSidebarRail = !railCollapsed && !immersiveMode

  return (
    <div
      className={`chat-shell${railCollapsed || immersiveMode ? ' chat-rail-collapsed' : ''}${showArtifactPane ? ' chat-artifact-open' : ''}${showOrbitPane ? ' chat-orbit-open' : ''}${immersiveMode ? ' chat-shell--immersive' : ''}`}
      data-home-motion={motionLevel}
    >
      {showSidebarRail && (
        <aside className="chat-rail recent-conversations" aria-labelledby="recent-goals-heading">
          <div className="chat-rail-top">
            <button
              type="button"
              className="secondary chat-rail-new"
              aria-label="Start new conversation"
              disabled={goals.busy || chat?.busy || chat?.documents?.busy}
              onClick={() => {
                chat?.clear()
                goals.newConversation()
                setContinuingId(null)
                setArtifactPaneOpen(false)
                setExternalQuery(null)
                setSteerFeedback('')
                setSteerError('')
              }}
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

          {(goals.items.length > 0 || chatItems.length > 0) && (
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
              onClick={() => { void goals.refresh(); if (!import.meta.env?.VITE_SHOWCASE) void refreshChats?.() }}
            >
              {goals.loading ? 'Loading…' : 'Refresh'}
            </button>
          </div>

          {goals.historyError && <p role="alert">{goals.historyError}</p>}
          {chat?.historyError && <p role="alert">{chat.historyError}</p>}
          {!goals.loading && !goals.items.length && !chatItems.length && !goals.historyError && (
            <div className="conversation-empty">
              <NavIcon name="activity" />
              <p>Your saved requests will appear here.</p>
            </div>
          )}
          {(filter || subject) && !visible.length && !visibleChats.length && <p className="muted" style={{ fontSize: '0.8rem' }}>No matches in loaded conversations.</p>}

          <ul className="chat-rail-list">
            {visibleChats.map(thread => (
              <li key={thread.id}>
                <button
                  aria-current={thread.id === chatThread?.id ? 'true' : undefined}
                  disabled={chat.busy || chat.documents?.busy || goals.busy || Boolean(goals.pending)}
                  onClick={() => {
                    goals.newConversation()
                    setContinuingId(null)
                    setExternalQuery(null)
                    void chat.open(thread.id)
                  }}
                >
                  <span className="chat-rail-item-body">
                    <strong>{thread.title}</strong>
                    <span className="chat-rail-item-meta">Conversation</span>
                  </span>
                  <time dateTime={thread.updatedAt}>{new Date(thread.updatedAt).toLocaleDateString()}</time>
                </button>
              </li>
            ))}
            {visible.map(({ goal, topic, projectId }) => (
              <li key={goal.id}>
                <button
                  aria-current={goal.id === goals.selected?.id ? 'true' : undefined}
                  disabled={chat?.busy || chat?.documents?.busy}
                  onClick={() => {
                    chat?.clear()
                    setContinuingId(null)
                    setExternalQuery(null)
                    setSteerFeedback('')
                    setSteerError('')
                    void goals.open(goal.id)
                  }}
                >
                  <span className="chat-rail-item-body">
                    <strong>{taskLabel(goal.title)}</strong>
                    <span className="chat-rail-item-meta">
                      {projectId && (
                        <span className="chat-topic-pill">
                          <span
                            className="chat-project-dot"
                            style={{ background: projectVisual(projectId).color }}
                            aria-hidden="true"
                          />
                          {projectTitle(projectId)}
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

      <div className={`chat-stage ${hasThread ? 'chat-stage--active' : 'chat-stage--welcome'}`}>
        {import.meta.env.VITE_HOME_ACCEPTANCE === 'true' && (
          <p className="draft-policy" role="note">
            <strong>Isolated development preview.</strong> Live local Ollama inference and runtime measurements.
            Workspace examples may be simulated. Production data is unavailable here.
          </p>
        )}
        <HomeAtmosphereCanvas
          mode={hasThread ? 'conversation' : immersiveMode ? 'immersive' : 'chamber'}
          coreState={canonicalOrbState}
          motionLevel={motionLevel}
          activeTaskCount={activeTasks.length}
          pendingGateCount={pendingApprovals.length + reviewItems.length}
          demoPulse={Boolean(demoPulse)}
          coreAnchor={immersiveMode ? { xPct: 50, yPct: 38 } : { xPct: 50, yPct: 34 }}
        />

        {/* Floating Stage HUD / Controls */}
        {!hasThread && (
          <header className={`home-stage-hud${immersiveMode ? ' is-companion' : ''}`}>
            <div className="home-stage-hud-left">
              {railCollapsed && !immersiveMode && (
                <button type="button" className="home-hud-pill" onClick={() => setRailCollapsed(false)}>
                  <NavIcon name="activity" />
                  <span>Threads ({conversations.length + chatItems.length})</span>
                </button>
              )}
              <span className={`home-core-readout state-${canonicalOrbState}`}>
                <span className={`pulse-dot ${canonicalOrbState === 'stopped' || canonicalOrbState === 'blocked' ? 'stopped' : canonicalOrbState === 'working' || canonicalOrbState === 'listening' || canonicalOrbState === 'thinking' ? 'active' : 'idle'}`} aria-hidden="true" />
                <strong>{immersiveMode ? 'JARVIS COMPANION' : 'JARVIS OS'}</strong>
                <span>{ORB_STATE_LABELS[canonicalOrbState]}</span>
              </span>
              {immersiveMode && (
                <span className="home-companion-meta" aria-label="Companion status telemetry">
                  <time>{companionTime}</time>
                  <span>· {agents.length} demo roles · {activeTasks.length} active tasks</span>
                </span>
              )}
            </div>

            <div className="home-stage-controls">
              {!immersiveMode && (
                <button
                  type="button"
                  className="home-hud-pill"
                  aria-expanded={showOrbitPane}
                  onClick={toggleOrbit}
                >
                  <span className={`pulse-dot ${activeTasks.length > 0 ? 'active' : 'idle'}`} aria-hidden="true" />
                  <span>Orbit · {activeTasks.length}</span>
                </button>
              )}
              <button
                type="button"
                className={`home-hud-pill${immersiveMode ? ' is-active' : ''}`}
                aria-pressed={immersiveMode}
                onClick={() => setImmersiveMode(v => !v)}
              >
                {immersiveMode ? <Minimize2 size={13} /> : <Maximize2 size={13} />}
                <span>{immersiveMode ? 'Exit Immersive · Esc' : 'Immersive'}</span>
              </button>
            </div>
          </header>
        )}

        {chatThread ? (
          <>
            <div className="chat-thread-bar">
              <div className="chat-thread-core-badge">
                <IntelligenceCore state={canonicalOrbState} activeAgents={activeTasks.length} size="xs" motionLevel={motionLevel} />
                <h2 id="conversation-heading">{chatThread.title}</h2>
              </div>
              <div className="chat-thread-badges">
                {!isShowcase && (
                  <button type="button" className="secondary" disabled={chat.busy || chat.loading}
                    onClick={() => setMemoryThreadId(chatThread.id)}>
                    Conversation memory
                  </button>
                )}
                {railCollapsed && (
                  <button type="button" className="secondary" onClick={() => setRailCollapsed(false)}>
                    Show conversations
                  </button>
                )}
              </div>
            </div>
            {memoryThreadId === chatThread.id && (
              <ConversationMemoryScope
                key={chatThread.id}
                id={chatThread.id}
                projects={memoryProjects}
                onClose={() => setMemoryThreadId(null)}
                onSaved={() => setMemoryThreadId(null)}
              />
            )}
            {memorySource?.conversationId === chatThread.id && (
              <PersonalMemoryRecord
                key={memorySource.turnId} source={memorySource} projects={memoryProjects}
                onClose={() => setMemorySource(null)}
                onSaved={() => {
                  setSavedMemoryTurnId(memorySource.turnId)
                  setMemorySource(null)
                }}
              />
            )}
            <div className="chat-scroll-region">
              <section className="chat-stream" aria-labelledby="conversation-heading" aria-live="polite">
                {chatThread.historyTruncated && <p className="muted">Showing the 40 most recent turns.</p>}
                {chatThread.turns.map(turn => (
                  <div key={turn.id}>
                    <div className="chat-turn chat-turn-user">
                      <article className="chat-bubble-user">
                        <div className="chat-turn-meta"><span>You</span></div>
                        <p>{turn.text}</p>
                        {!isShowcase && !turn.documentGrounded && !turn.documentAnswer && (
                          <button type="button" className="secondary" aria-haspopup="dialog"
                            onClick={() => setMemorySource({
                              conversationId: chatThread.id, turnId: turn.id,
                              title: chatThread.title, userText: turn.text,
                            })}>
                            Save as memory
                          </button>
                        )}
                        {savedMemoryTurnId === turn.id && <small role="status">Memory saved</small>}
                      </article>
                    </div>
                    <article className="chat-assistant-card" aria-label="Jarvis reply">
                      <div className="chat-assistant-who">
                        <span className="chat-assistant-avatar" aria-hidden="true"><NavIcon name="sparkles" /></span>
                        <div><strong>Jarvis</strong><p className="muted">{turn.model}</p></div>
                      </div>
                      {turn.documentAnswer
                        ? <HomeDocumentAnswer answer={turn.documentAnswer} project={chatThread.documents?.[0]?.projectId} />
                        : <p style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{turn.reply}</p>}
                      <small className="muted">Received <time dateTime={turn.observedAt}>{new Date(turn.observedAt).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}</time></small>
                    </article>
                  </div>
                ))}
                <div ref={chatTail} aria-hidden="true" />
              </section>
            </div>
            {acceptedWork?.conversationId === chatThread.id && acceptedWorkScope?.actorId === acceptedWork.actorId && (
              <HomeAcceptedWork conversationId={chatThread.id} actorId={acceptedWork.actorId}
                revision={acceptedWorkScope.revision} refreshing={results.loading} onClose={() => setAcceptedWork(null)} />
            )}
            <div className="chat-composer-dock">
              {acceptedWorkScope && results.actorId && !results.error && !isShowcase && (
                <button type="button" className="secondary" disabled={chat.busy || chat.loading}
                  onClick={() => setAcceptedWork({ conversationId: chatThread.id, actorId: acceptedWorkScope.actorId })}>
                  Accepted work
                </button>
              )}
              <GoalComposer
                key={chatThread.id}
                coreStateOverride={canonicalOrbState}
                motionLevel={motionLevel}
                showStarters={false}
                showProactiveSignal={false}
                onTypingStateChange={setComposerTyping}
              />
            </div>
          </>
        ) : !goals.selected ? (
          <div className={`chat-welcome-inner${immersiveMode ? ' is-immersive' : ''}`}>
            <GoalComposer
              key="new"
              continuingId={continuingId}
              cancelFollowUp={() => setContinuingId(null)}
              coreStateOverride={canonicalOrbState}
              motionLevel={motionLevel}
              immersive={immersiveMode}
              showStarters={!immersiveMode}
              showProactiveSignal
              proactiveSignal={proactiveSignal}
              onTypingStateChange={setComposerTyping}
              onBusyStateChange={setComposerBusy}
              onAnsweredChange={setComposerAnswered}
              externalQuery={externalQuery}
            />
          </div>
        ) : (
          <>
            <div className="chat-thread-bar">
              <div className="chat-thread-core-badge">
                <IntelligenceCore
                  state={canonicalOrbState}
                  activeAgents={activeTasks.length}
                  size="xs"
                  motionLevel={motionLevel}
                />
              </div>
              <div className="chat-thread-title">
                <h2 id="conversation-heading">{taskLabel(goals.selected.title)}</h2>
                <div className="chat-thread-badges">
                  {railCollapsed && !immersiveMode && (
                    <button
                      type="button"
                      className="link-button"
                      style={{ fontSize: '0.74rem', padding: 0 }}
                      onClick={() => setRailCollapsed(false)}
                    >
                      Threads ({conversations.length + chatItems.length})
                    </button>
                  )}
                  <span className="draft-badge">{status}</span>
                  <span>{subjectFor(goals.selected.messages.map(m => m.content).join(' '))}</span>
                  {selectedTask?.projectId && (
                    <Link to={'/projects?id=' + encodeURIComponent(selectedTask.projectId)}>
                      Open project · {projectTitle(selectedTask.projectId)}
                    </Link>
                  )}
                </div>
              </div>
              <div className="chat-thread-actions">
                {!immersiveMode && (
                  <button
                    type="button"
                    className="secondary"
                    aria-pressed={showOrbitPane}
                    onClick={toggleOrbit}
                  >
                    <NavIcon name="activity" />Active Orbit
                  </button>
                )}
                <button
                  type="button"
                  className="secondary"
                  aria-pressed={immersiveMode}
                  onClick={() => setImmersiveMode(v => !v)}
                >
                  {immersiveMode ? <Minimize2 size={14} /> : <Maximize2 size={14} />}
                  <span>{immersiveMode ? 'Exit Immersive' : 'Immersive'}</span>
                </button>
                <button
                  type="button"
                  className="secondary"
                  onClick={() => {
                    goals.newConversation()
                    setContinuingId(null)
                    setArtifactPaneOpen(false)
                    setExternalQuery(null)
                  }}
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
                        <strong>Pending approval · {taskLabel(approval.title)} ({approval.riskLevel} risk)</strong>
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
                            // Hide old content at once. A successful sync will
                            // rediscover the reviewer even within the same millisecond.
                            results.invalidate()
                            void refreshState(() => { void refreshResults() })
                            void inspect(goals.selected!.id)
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
                      {results.operatorMissing && selectedTask?.result && (
                        <section className="reviewer-setup">
                          <h3>Saved output is ready</h3>
                          <p>Enable the separate local reviewer to read and decide saved results. This does not grant execution permission.</p>
                          <button type="button" className="secondary" disabled={results.busy} onClick={() => void results.setup()}>
                            Enable local result review
                          </button>
                        </section>
                      )}
                      {(results.error || taskReadError) && <p role="alert">{results.error || taskReadError}{' '}<button type="button" className="link-button" disabled={results.loading} onClick={() => void refreshResults()}>Refresh results</button></p>}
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
                coreStateOverride={canonicalOrbState}
                motionLevel={motionLevel}
                onTypingStateChange={setComposerTyping}
                onBusyStateChange={setComposerBusy}
                onAnsweredChange={setComposerAnswered}
                externalQuery={externalQuery}
              />
            </div>
          </>
        )}
      </div>

      <AnimatePresence>
        {showOrbitPane && (
          <motion.aside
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
                  {isShowcase && demoPulse
                    ? 'Showcase live'
                    : `${activeTasks.length} active`}
                </span>
              </div>
              <button type="button" className="ghost" aria-label="Close Active Orbit" onClick={() => setOrbitOpen(false)}>
                <NavIcon name="close" />
              </button>
            </div>

            <div className="chat-orbit-core-panel">
              <IntelligenceCore state={canonicalOrbState} activeAgents={activeTasks.length} size="sm" motionLevel={motionLevel} />
              <p className="chat-orbit-caption">
                {agents.length} demo roles · {pendingApprovals.length} approval gate{pendingApprovals.length === 1 ? '' : 's'}
              </p>
            </div>

            <div className="chat-orbit-section">
              <div className="chat-orbit-section-head">
                <h4>Active work</h4>
                <Link to="/tasks">All tasks →</Link>
              </div>
              <div className="chat-orbit-list">
                {(activeTasks.length ? activeTasks : work.filter(t => t.status === 'under_review')).slice(0, 4).map(task => {
                  const ownerId = task.assignedAgentIds?.[0] ?? 'jarvis'
                  const owner = agents.find(a => a.id === ownerId)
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
                        <span className="chat-orbit-task-title">{taskLabel(task.title)}</span>
                        <span className="chat-orbit-task-pct">{pct}%</span>
                      </div>
                      <div className="chat-orbit-progress" aria-hidden="true">
                        <span style={{ width: `${Math.max(8, pct)}%` }} />
                      </div>
                    </button>
                  )
                })}
                {!activeTasks.length && !work.some(t => t.status === 'under_review') && (
                  <p className="muted" style={{ margin: 0, fontSize: '0.78rem' }}>No active or review task records loaded.</p>
                )}
              </div>
            </div>

            {reviewItems.length > 0 && (
              <div className="chat-orbit-approval">
                <div>
                  <strong>{reviewItems.length} output review{reviewItems.length === 1 ? '' : 's'} ready</strong>
                  <p>{taskLabel(reviewItems[0]?.taskTitle ?? '')}</p>
                </div>
                <Link className="secondary" to={`/inbox?exec=${encodeURIComponent(reviewItems[0]!.execution.executionId)}`}>
                  Review in Inbox →
                </Link>
              </div>
            )}

            {pendingApprovals.length > 0 && (
              <div className="chat-orbit-approval">
                <div>
                  <strong>{pendingApprovals.length} pending approval{pendingApprovals.length === 1 ? '' : 's'}</strong>
                  <p>{taskLabel(pendingApprovals[0]?.title ?? '')}</p>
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
