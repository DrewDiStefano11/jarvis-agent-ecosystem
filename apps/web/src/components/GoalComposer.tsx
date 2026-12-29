import { Link } from 'react-router-dom'
import { Mic } from 'lucide-react'
import { useEffect, useRef, useState, type ChangeEvent } from 'react'
import { projectGroups, suggestProject } from '../state/projects'
import type { HomeMotionLevel } from '../state/homePreferences'
import { isActionableGoal, isExplicitDraft, needsClarification, parseSteeringCommand, taskLabel, workspaceQuestion, type SteeringAction } from '../state/workspaceQuestions'
import { HostedChatChoice } from './HostedChatChoice'
import { HomeDocumentAttachments } from './HomeDocumentAttachments'
import type { HostedChoice } from '../state/useConversationState'
import { WorkspaceAnswer } from './WorkspaceAnswer'
import { NavIcon } from './NavIcon'
import { HomeHorizonBackdrop, IntelligenceCore, type IntelligenceState } from './IntelligenceCore'
import { SelectMenu, type SelectOption } from './SelectMenu'
import { GoalPlanningControls } from './GoalPlanningControls'
import { readPrefs } from '../state/preferences'
import { useAppStore } from '../state/AppStore'
import '../styles/home.css'

const starters = [
  { icon: 'activity', label: 'What’s running?', sub: 'Live tasks & progress' },
  { icon: 'approvals', label: 'What needs my approval?', sub: 'Pending review gates' },
  { icon: 'tasks', label: 'What’s queued?', sub: 'Upcoming drafts & runs' },
  { icon: 'inbox', label: 'Daily briefing', sub: 'Workforce pulse summary' },
]

const modeOptions: SelectOption[] = [
  { value: 'auto', label: 'Automatic', description: 'Routes chat, workspace lookups, and explicit goals', icon: 'sparkles' },
  { value: 'goal', label: 'Goal', description: 'Submit objective for bounded planning', icon: 'tasks' },
  { value: 'draft', label: 'Draft only', description: 'Save request without starting a model run', icon: 'file' },
  { value: 'research', label: 'Research', description: 'Bounded planning draft (external web inactive)', icon: 'search' },
  { value: 'monitor', label: 'Monitor', description: 'Save monitoring intent (cron disabled)', icon: 'planning' },
]

const MAX_FILE_BYTES = 32_768
const ACCEPTED_EXTENSIONS = /\.(txt|md|markdown|json|csv|ts|tsx|js|jsx|py|yml|yaml|log)$/i

function greetingForHour() {
  const hour = new Date().getHours()
  if (hour < 12) return 'Good morning.'
  if (hour < 18) return 'Good afternoon.'
  return 'Good evening.'
}

interface AttachedReference {
  name: string
  content: string
}

export interface ProactiveSignal {
  tone: 'info' | 'review' | 'approval' | 'warning' | 'success'
  label: string
  detail: string
  actionLabel: string
  onAction: () => void
}

interface Props {
  continuingId?: string | null
  cancelFollowUp?: () => void
  initialProject?: string
  initialPrompt?: string
  contextLabel?: string
  close?: () => void
  onSteerTask?: (action: SteeringAction) => Promise<void>
  orbitOpen?: boolean
  onToggleOrbit?: () => void
  coreStateOverride?: IntelligenceState
  motionLevel?: HomeMotionLevel
  immersive?: boolean
  showPulseStrip?: boolean
  showStarters?: boolean
  showProactiveSignal?: boolean
  proactiveSignal?: ProactiveSignal | null
  onTypingStateChange?: (typing: boolean) => void
  onBusyStateChange?: (busy: boolean) => void
  onAnsweredChange?: (answered: boolean) => void
  externalQuery?: { id: number; text: string } | null
}

export function GoalComposer({
  continuingId,
  cancelFollowUp,
  initialProject = '',
  initialPrompt = '',
  contextLabel,
  close,
  onSteerTask,
  coreStateOverride,
  motionLevel = 'high',
  immersive = false,
  showStarters = true,
  showProactiveSignal = true,
  proactiveSignal = null,
  onTypingStateChange,
  onBusyStateChange,
  onAnsweredChange,
  externalQuery = null,
}: Props) {
  const { goals, chat, runtime, tasks, system, connection, error, resyncRequired, demoPulse, refresh: refreshState } = useAppStore()
  const { refresh: refreshPlanning } = goals.planning
  useEffect(() => { void refreshPlanning() }, [refreshPlanning])

  const activeTasks = (tasks ?? []).filter(t => ['in_progress', 'planning', 'assigned'].includes(t.status))
  const activeWorkCount = activeTasks.length

  const selectedId = goals.selected?.id
  const selectedTask = tasks.find(task => task.id === goals.selected?.taskId)
  const fileInputRef = useRef<HTMLInputElement>(null)

  const [receipt, setReceipt] = useState('')
  const [draft, setDraft] = useState(initialPrompt)
  const [mode, setMode] = useState<string>(() => readPrefs().defaultMode)
  const [reply, setReply] = useState<{ text: string; projectId: string; goalId?: string; extId?: number }>({
    text: '',
    projectId: '',
    goalId: goals.selected?.id,
  })
  const [attachment, setAttachment] = useState<AttachedReference | null>(null)
  const [attachmentError, setAttachmentError] = useState('')
  const [readingAttachment, setReadingAttachment] = useState(false)
  const submitting = Boolean(goals.busy || chat?.busy || chat?.loading || readingAttachment)
  const locked = submitting || Boolean(goals.pending)
  const [project, setProject] = useState(initialProject)
  const [voiceInfoOpen, setVoiceInfoOpen] = useState(false)

  const projects = [...projectGroups(tasks).keys()].filter(Boolean)
  const policy = goals.planning.policy
  const canPlan = Boolean(policy?.enabled && policy.expiresAt && !policy.unavailableReason && policy.admittedGoals < policy.maximumGoals)
  const text = goals.pending?.request ?? draft
  const parentId = goals.pending ? goals.pending.continuedFromGoalId : continuingId === selectedId ? continuingId : null
  const scope = goals.pending ? goals.pending.projectId : parentId ? selectedTask?.projectId : project
  const outsideScope = canPlan && policy?.projectId && policy.projectId !== scope
  const parentTitle = goals.items.find(goal => goal.id === parentId)?.title ?? parentId

  const answer = externalQuery && reply.extId !== externalQuery.id
    ? externalQuery.text
    : reply.goalId === goals.selected?.id
      ? reply.text
      : ''
  const replyProjectId = externalQuery && reply.extId !== externalQuery.id ? '' : reply.projectId
  const setAnswer = (value: string) => {
    setReply({ text: value, projectId: scope ?? '', goalId: goals.selected?.id, extId: externalQuery?.id })
    onAnsweredChange?.(Boolean(workspaceQuestion(value)))
  }

  const homeDocuments = !close && !parentId && !import.meta.env?.VITE_SHOWCASE && !goals.pending
    && !attachment && chat?.documents
  const documentMode = Boolean(homeDocuments && (homeDocuments.visible.length || homeDocuments.uploads.length
    || homeDocuments.changed || homeDocuments.busy || chat.selected?.documentsUnavailable))
  const documentBlocked = Boolean(documentMode && homeDocuments && (homeDocuments.busy || homeDocuments.uploads.length
    || !homeDocuments.visible.length || chat.selected?.documentsUnavailable
    || homeDocuments.visible.some(item => item.status !== 'ready' && item.status !== 'partial')))
  const steeringCmd = !documentMode && !close && !chat?.selected && !goals.pending && !attachment && mode === 'auto' && selectedTask && onSteerTask
    ? (/\b(task|work|goal|job)\b/i.test(text) ? parseSteeringCommand(text) : null)
    : null
  const lookup = !documentMode && !steeringCmd && !goals.pending && !attachment && mode === 'auto' && workspaceQuestion(text)
  const missingScope = Boolean(lookup && parentId && !scope)
  const question = !missingScope && lookup
  const draftOnly = mode === 'draft' || (mode === 'auto' && isExplicitDraft(text))
  const conversation = Boolean(chat && !close && !parentId && !attachment && !import.meta.env?.VITE_SHOWCASE
    && (documentMode || (mode === 'auto' && !draftOnly && !goals.pending && !steeringCmd && !question
    && (chat.selected || !isActionableGoal(text)))))
  const conversationScope = chat?.sendingHosted
    ? 'Hosted conversation · One message only'
    : documentMode ? 'Local conversation · Library documents' : 'Local conversation · Text responses only'
  const clarify = missingScope || (!conversation && !steeringCmd && !question && !goals.pending && !attachment && mode === 'auto' && needsClarification(text))
  const answered = workspaceQuestion(answer)
  const plan = goals.pending ? Boolean(goals.pending.planningConsent) : !steeringCmd && !draftOnly && mode !== 'monitor' && !conversation && !clarify && !question && canPlan && !outsideScope
  const action = chat?.busy ? 'Waiting for Jarvis…' : goals.busy ? 'Saving…' : goals.pending ? 'Retry same request' : steeringCmd ? `Confirm ${steeringCmd} task` : clarify ? 'Choose a mode' : question ? 'Show answer' : conversation ? 'Send message' : plan ? 'Send for bounded planning' : 'Save goal'
  const suggestion = !project && !parentId && !goals.pending && suggestProject(text, projects)

  // Real system activity state for the Intelligence Core
  const stale = Boolean(error || resyncRequired || connection !== 'connected')
  const activeCount = (tasks ?? []).filter(t => ['in_progress', 'planning', 'retrying'].includes(t.status)).length
  const fallbackOrbState: IntelligenceState = system?.emergencyStop
    ? 'stopped'
    : (connection !== 'connected' && !import.meta.env?.VITE_SHOWCASE)
      ? 'offline'
      : (stale && !import.meta.env?.VITE_SHOWCASE)
        ? 'warning'
        : goals.busy
          ? 'thinking'
          : text.trim().length > 0
            ? 'listening'
            : answered
              ? 'responding'
              : (activeCount > 0 && (!import.meta.env?.VITE_SHOWCASE || Boolean(demoPulse)))
                ? 'working'
                : 'idle'
  const orbState = coreStateOverride ?? fallbackOrbState

  const routerBadge = import.meta.env?.VITE_SHOWCASE
    ? 'Free-tier router · $0.00'
    : policy?.unavailableReason
      ? 'Router paused'
      : canPlan
        ? 'Bounded router · $0.00'
        : 'Local / draft · $0.00'

  const autoIntentLabel = !text.trim()
    ? ''
    : steeringCmd
      ? `Steering: ${steeringCmd}`
      : question
        ? 'Workspace lookup'
        : clarify
          ? 'Mode needed'
          : conversation ? 'Conversation' : mode === 'monitor'
            ? 'Monitoring draft (cron off)'
            : mode === 'research'
              ? 'Bounded research draft'
              : plan
                ? 'Bounded planning'
                : 'Draft intake'

  const composeSubmissionText = () => {
    const base = mode === 'monitor' && !text.startsWith('[Monitor specification]')
      ? `[Monitor specification] ${text}`
      : mode === 'research' && !text.startsWith('[Research request]')
        ? `[Research request] ${text}`
        : text
    if (!attachment) return base
    const header = `\n\n[Untrusted reference file: ${attachment.name}]\n`
    const budget = Math.max(0, 2000 - base.length - header.length)
    return budget > 20 ? `${base}${header}${attachment.content.slice(0, budget)}` : base
  }

  const handleFileChange = async (event: ChangeEvent<HTMLInputElement>) => {
    setAttachmentError('')
    const file = event.target.files?.[0]
    event.target.value = ''
    if (!file || locked) return
    if (!ACCEPTED_EXTENSIONS.test(file.name)) {
      setAttachmentError('Unsupported file type. Attach plain text, Markdown, JSON, CSV, or source code.')
      return
    }
    if (file.size > MAX_FILE_BYTES) {
      setAttachmentError('File exceeds 32 KB text attachment limit.')
      return
    }
    try {
      setReadingAttachment(true)
      const content = await file.text()
      setAttachment({ name: file.name, content: content.trim() })
    } catch {
      setAttachmentError('Could not read the selected file.')
    } finally {
      setReadingAttachment(false)
    }
  }

  async function sendChat(hosted?: HostedChoice) {
    if (!conversation || !text.trim() || submitting || documentBlocked || (hosted && documentMode)) return
    setReply({ text: '', projectId: '', goalId: goals.selected?.id, extId: externalQuery?.id })
    const sent = hosted ? await chat.send(text.trim(), hosted) : await chat.send(text.trim())
    if (sent) {
      setDraft('')
      onTypingStateChange?.(false)
      goals.newConversation()
    }
  }

  const submit = async () => {
    if (submitting) return
    if (steeringCmd && onSteerTask) {
      onBusyStateChange?.(true)
      try {
        await onSteerTask(steeringCmd)
        setDraft('')
        onTypingStateChange?.(false)
      } finally {
        onBusyStateChange?.(false)
      }
      return
    }
    if (question) {
      setReceipt('')
      setAnswer(text)
      setDraft('')
      onTypingStateChange?.(false)
      if (!close) setProject('')
      return
    }
    if (conversation) {
      await sendChat()
      return
    }
    if (clarify) { document.getElementById('request-mode')?.focus(); return }
    if (import.meta.env?.VITE_SHOWCASE) return
    setAnswer('')
    onBusyStateChange?.(true)
    try {
      const payload = goals.pending ? text : composeSubmissionText()
      const saved = await goals.submit(payload, plan, parentId ?? undefined, scope || undefined)
      chat?.clear()
      setMode('auto')
      setProject(initialProject)
      setDraft('')
      onTypingStateChange?.(false)
      setAttachment(null)
      setAttachmentError('')
      cancelFollowUp?.()
      if (close) setReceipt(saved.title)
      await Promise.all([refreshState(), refreshPlanning()])
    } catch { /* Shared state retains the exact submission for retry. */ }
    finally {
      onBusyStateChange?.(false)
    }
  }

  const composedLength = goals.pending ? text.length : composeSubmissionText().length

  return (
    <div className="composer-workspace">
      {close && (
        <p>
          Ask about tasks or submit a new goal.
          {contextLabel && (
            <>
              {' '}Context · <strong>{contextLabel}</strong>
            </>
          )}
          {project && (
            <>
              {' '}Current project · <strong>{project}</strong>
            </>
          )}
        </p>
      )}
      {receipt && (
        <p role="status">
          Saved · {receipt} <Link to="/" onClick={close}>Open conversation</Link>
        </p>
      )}
      {!close && !goals.selected && !chat?.selected && !answered && (
        <section className={`goal-welcome${immersive ? ' is-immersive' : ''}`} aria-labelledby="goal-heading">
          <HomeHorizonBackdrop />
          <div className="goal-welcome-core">
            <IntelligenceCore
              state={orbState}
              activeAgents={activeWorkCount}
              size={immersive ? 'xl' : 'lg'}
              motionLevel={motionLevel}
              interactive
            />
          </div>
          <p className="goal-welcome-eyebrow">{greetingForHour()} JARVIS AI OS</p>
          <h1 id="goal-heading">{immersive ? 'Jarvis Companion Active' : 'What can I help with?'}</h1>
        </section>
      )}
      {!close && !goals.selected && !chat?.selected && !answered && showProactiveSignal && proactiveSignal && (
        <div className="home-proactive-row">
          <div className={`home-proactive-pill tone-${proactiveSignal.tone}`} role="status">
            <span className="home-proactive-dot" aria-hidden="true" />
            <span className="home-proactive-copy">
              <strong>{proactiveSignal.label}</strong>
              <span>{proactiveSignal.detail}</span>
            </span>
            <button
              type="button"
              className="home-proactive-action"
              onClick={proactiveSignal.onAction}
            >
              {proactiveSignal.actionLabel} →
            </button>
          </div>
        </div>
      )}
      {answered && (
        <div className="quick-answer">
          <div className="conversation-heading">
            <div className="conversation-heading-who">
              <IntelligenceCore state={orbState} activeAgents={activeWorkCount} size="xs" motionLevel={motionLevel} />
              <h2>{answer}</h2>
            </div>
            <button onClick={() => setAnswer('')} className="secondary">Dismiss</button>
          </div>
          <WorkspaceAnswer question={answered} projectId={replyProjectId} close={close} />
        </div>
      )}

      {!close && chat?.busy && <p role="status" className="draft-policy">{chat.sendingHosted ? 'Waiting for the hosted reply…' : 'Jarvis is preparing a local reply…'}</p>}
      {!close && chat?.canCancelDocument && <button type="button" className="link-button"
        onClick={chat.cancelDocument}>Cancel document answer</button>}
      {!close && chat?.error && <p role="alert" className="draft-policy">{chat.error}</p>}
      <form id="goal-form" className="goal-composer" onSubmit={event => { event.preventDefault(); void submit() }}
        onDragOver={event => {
          if (homeDocuments && event.dataTransfer.types.includes('Files')) event.preventDefault()
        }}
        onDrop={event => {
          if (!homeDocuments || !event.dataTransfer.types.includes('Files')) return
          event.preventDefault()
          if (!locked && !chat.selected?.documentsUnavailable) homeDocuments.stage(Array.from(event.dataTransfer.files))
        }}>
        {parentId && (
          <div className="followup-banner" role="status">
            <span>
              Following up on: <strong>{taskLabel(parentTitle ?? 'Previous request')}</strong>. {scope && <>Project: {scope}. </>}
              Creates linked work with its own planning consent.
            </span>
            {!goals.pending && (
              <button type="button" className="link-button" onClick={() => cancelFollowUp?.()}>
                Start as a new goal instead
              </button>
            )}
          </div>
        )}

        <div className="compose-input-row">
          <textarea
            id="goal-request"
            aria-label="Describe your goal"
            aria-describedby="submission-scope"
            placeholder="Ask Jarvis, steer a task, or describe a goal…"
            value={text}
            maxLength={2000}
            rows={1}
            readOnly={locked}
            onChange={event => {
              const next = event.target.value
              setDraft(next)
              onTypingStateChange?.(next.trim().length > 0)
            }}
            onKeyDown={event => {
              if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
                event.preventDefault()
                if (!submitting && Array.from(text.trim()).length >= (conversation ? 1 : 3)) event.currentTarget.form?.requestSubmit()
              }
            }}
          />
        </div>

        {attachment && (
          <div className="compose-attachments">
            <span className="compose-attachment-chip">
              <NavIcon name="file" />
              {attachment.name} (untrusted text)
              <button type="button" disabled={locked} aria-label={`Remove ${attachment.name}`} onClick={() => setAttachment(null)}>×</button>
            </span>
          </div>
        )}
        {attachmentError && <p role="alert" style={{ color: 'var(--danger)', fontSize: '0.78rem', margin: '6px 0 0' }}>{attachmentError}</p>}
        {voiceInfoOpen && (
          <p className="compose-voice-notice" role="status">
            Voice interface ready at the UI layer — local speech-to-text is not yet connected. Enter a command or question below.
          </p>
        )}

        {homeDocuments && <HomeDocumentAttachments chat={chat} projects={projects} disabled={locked} />}

        <div className="compose-toolbar">
          <div className="compose-toolbar-left">
            {!import.meta.env?.VITE_SHOWCASE && (
              <>
                <input
                  ref={fileInputRef}
                  type="file"
                  accept=".txt,.md,.markdown,.json,.csv,.ts,.tsx,.js,.jsx,.py,.yml,.yaml,.log"
                  hidden
                  disabled={locked || documentMode}
                  onChange={event => void handleFileChange(event)}
                />
                <button
                  type="button"
                  className="compose-attach-btn"
                  aria-label="Attach text or code file"
                  title="Attach text or code file (untrusted reference data)"
                  disabled={locked || documentMode}
                  onClick={() => fileInputRef.current?.click()}
                >
                  <NavIcon name="paperclip" />
                  <span>{homeDocuments ? 'Goal reference' : 'Attach'}</span>
                </button>
              </>
            )}

            <SelectMenu
              id="request-mode"
              ariaLabel="Request mode"
              value={documentMode ? 'auto' : goals.pending ? plan ? 'auto' : 'draft' : mode}
              options={modeOptions}
              disabled={locked || documentMode}
              onChange={value => { if (!locked) setMode(value) }}
            />

            {!close && (
              <button
                type="button"
                className={`compose-voice-btn${voiceInfoOpen ? ' is-open' : ''}`}
                aria-label="Voice input readiness"
                aria-pressed={voiceInfoOpen}
                title="Voice input readiness"
                onClick={() => setVoiceInfoOpen(v => !v)}
              >
                <Mic size={14} />
              </button>
            )}

            {autoIntentLabel && <span className="compose-intent-pill">{autoIntentLabel}</span>}

            {!conversation && (text || project) && !parentId && !import.meta.env?.VITE_SHOWCASE && (
              <label className="goal-project">
                <span>Project</span>
                <input
                  aria-label="Goal project ID"
                  list="project-ids"
                  placeholder="Optional ID"
                  maxLength={120}
                  form="goal-form"
                  pattern="[A-Za-z0-9][A-Za-z0-9._:\-]{0,119}"
                  title="Start with a letter or number. Use letters, numbers, periods, underscores, colons or hyphens."
                  disabled={locked}
                  value={scope ?? ''}
                  onChange={event => setProject(event.target.value)}
                />
                <datalist id="project-ids">{projects.map(id => <option key={id} value={id} />)}</datalist>
              </label>
            )}
          </div>

          <div className="compose-toolbar-right">
            {text && <small className="muted" style={{ fontSize: '0.72rem' }}>{composedLength.toLocaleString()} / 2,000</small>}
            <Link to="/models" className="compose-model-pill" title="Inspect free-tier model configuration">
              <NavIcon name="sparkles" />
              <span>{chat?.sendingHosted ? 'Hosted message' : routerBadge}</span>
            </Link>
            <button
              className="primary compose-send-btn"
              disabled={(import.meta.env?.VITE_SHOWCASE && !question) || submitting || documentBlocked || Array.from(text.trim()).length < (conversation ? 1 : 3)}
              type="submit"
              aria-label={action}
              title={action}
            >
              <NavIcon name="send" />
            </button>
          </div>
        </div>
      </form>

      <div className="draft-policy" id="submission-scope" aria-live="polite">
        <span>
          {goals.pending && !goals.busy && 'Retry same request · '}
          {steeringCmd
            ? `Steer linked task directly (${steeringCmd}) without creating a duplicate task`
            : missingScope
              ? 'This follow-up has no known project. Start a new request for a workspace-wide lookup.'
              : clarify
                ? 'I can check task status and approvals here. Try “Status of” plus a task title, or choose Goal to submit work.'
                : question
                  ? 'Read-only workspace answer · No task or model request'
                  : conversation ? conversationScope : import.meta.env?.VITE_SHOWCASE
                    ? 'Sample preview · Try a quick question below'
                    : mode === 'monitor'
                      ? 'Monitoring specification saved as draft · Recurring schedules are disabled'
                      : mode === 'research'
                        ? plan
                          ? 'Research objective queued for bounded planning · External web browsing inactive'
                          : 'Research objective saved as draft · External web browsing inactive'
                        : plan
                          ? 'Send for bounded planning · Review required before any workspace action'
                          : !goals.pending && outsideScope && mode !== 'draft'
                            ? `Draft only · Planning is limited to ${policy?.projectId}`
                            : 'Save goal as a draft · No execution'}
        </span>
        {conversation && !documentMode && text.trim() && !chat.selected && !submitting
          && !goals.selected && !scope && !system?.emergencyStop && (
          <HostedChatChoice
            key={runtime?.actorId}
            message={text}
            actorId={runtime?.actorId}
            send={sendChat}
          />
        )}
        {suggestion && !locked && !import.meta.env?.VITE_SHOWCASE && (
          <button className="link-button" onClick={() => setProject(suggestion)}>Use project {suggestion}</button>
        )}
      </div>

      {goals.error && (
        <div role="alert" className="goal-error">
          <strong>{goals.pending ? 'Submission could not be confirmed' : 'Conversation unavailable'}</strong>
          <p>{goals.error}</p>
          {goals.pending && (
            <p>
              Your original request and retry key are retained. Retry this same request to recover its outcome
              without creating duplicate work.
            </p>
          )}
        </div>
      )}

      {showStarters && !immersive && (!goals.selected || close) && !parentId && !goals.pending && !project && !text && mode === 'auto' && (
        <div className="goal-starters" aria-label="Workspace questions">
          {starters.map(starter => (
            <button key={starter.label} disabled={goals.busy} onClick={() => setAnswer(starter.label)} title={starter.sub}>
              <NavIcon name={starter.icon} />
              <span>{starter.label}</span>
            </button>
          ))}
        </div>
      )}

      {!close && !immersive && <GoalPlanningControls />}
    </div>
  )
}
