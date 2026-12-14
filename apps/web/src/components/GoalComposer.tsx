import { Link } from 'react-router-dom'
import { useEffect, useRef, useState, type ChangeEvent } from 'react'
import { projectGroups, suggestProject } from '../state/projects'
import { needsClarification, parseSteeringCommand, workspaceQuestion, type SteeringAction } from '../state/workspaceQuestions'
import { WorkspaceAnswer } from './WorkspaceAnswer'
import { NavIcon } from './NavIcon'
import { SelectMenu, type SelectOption } from './SelectMenu'
import { GoalPlanningControls } from './GoalPlanningControls'
import { useAppStore } from '../state/AppStore'
import '../styles/home.css'

const starters = [
  { icon: 'activity', label: 'What’s running?', sub: 'Live tasks & progress' },
  { icon: 'approvals', label: 'What needs my approval?', sub: 'Pending review gates' },
  { icon: 'tasks', label: 'What’s queued?', sub: 'Upcoming drafts & runs' },
  { icon: 'inbox', label: 'Daily briefing', sub: 'Workforce pulse summary' },
]

const modeOptions: SelectOption[] = [
  { value: 'auto', label: 'Automatic', description: 'Detects status lookups, steering, or planning', icon: 'sparkles' },
  { value: 'goal', label: 'Goal', description: 'Submit objective for bounded planning', icon: 'tasks' },
  { value: 'draft', label: 'Draft only', description: 'Save request without starting a model run', icon: 'file' },
  { value: 'research', label: 'Research', description: 'Bounded planning draft (external web inactive)', icon: 'search' },
  { value: 'monitor', label: 'Monitor', description: 'Save monitoring intent (cron disabled)', icon: 'planning' },
]

const MAX_FILE_BYTES = 32_768
const ACCEPTED_EXTENSIONS = /\.(txt|md|markdown|json|csv|ts|tsx|js|jsx|py|yml|yaml|log)$/i

function IntelligenceOrb({ state }: { state: 'idle' | 'active' | 'warning' | 'stopped' }) {
  return (
    <div className="jarvis-orb-wrap" data-state={state} aria-hidden="true">
      <span className="jarvis-orb-halo" />
      <span className="jarvis-orb-ring" />
      <span className="jarvis-orb-ring-inner" />
      <span className="jarvis-orb-core"><NavIcon name="sparkles" /></span>
    </div>
  )
}

interface AttachedReference {
  name: string
  content: string
}

interface Props {
  continuingId?: string | null
  cancelFollowUp?: () => void
  initialProject?: string
  close?: () => void
  onSteerTask?: (action: SteeringAction) => Promise<void>
}

export function GoalComposer({ continuingId, cancelFollowUp, initialProject = '', close, onSteerTask }: Props) {
  const { goals, tasks, approvals, system, connection, error, resyncRequired, refresh: refreshState } = useAppStore()
  const { refresh: refreshPlanning } = goals.planning
  useEffect(() => { void refreshPlanning() }, [refreshPlanning])

  const activeWorkCount = (tasks ?? []).filter(t => ['in_progress', 'planning', 'assigned'].includes(t.status)).length
  const completedWorkCount = (tasks ?? []).filter(t => t.status === 'completed').length
  const pendingApprovalCount = (approvals ?? []).filter(a => a.status === 'pending').length

  const selectedId = goals.selected?.id
  const selectedTask = tasks.find(task => task.id === goals.selected?.taskId)
  const fileInputRef = useRef<HTMLInputElement>(null)

  const [receipt, setReceipt] = useState('')
  const [draft, setDraft] = useState('')
  const [mode, setMode] = useState('auto')
  const [reply, setReply] = useState({ text: '', projectId: '', goalId: goals.selected?.id })
  const [attachment, setAttachment] = useState<AttachedReference | null>(null)
  const [attachmentError, setAttachmentError] = useState('')
  const [project, setProject] = useState(initialProject)

  const answer = reply.goalId === goals.selected?.id ? reply.text : ''
  const setAnswer = (value: string) => setReply({ text: value, projectId: scope ?? '', goalId: goals.selected?.id })

  const projects = [...projectGroups(tasks).keys()].filter(Boolean)
  const policy = goals.planning.policy
  const canPlan = Boolean(policy?.enabled && policy.expiresAt && !policy.unavailableReason && policy.admittedGoals < policy.maximumGoals)
  const text = goals.pending?.request ?? draft
  const parentId = goals.pending ? goals.pending.continuedFromGoalId : continuingId === selectedId ? continuingId : null
  const scope = goals.pending ? goals.pending.projectId : parentId ? selectedTask?.projectId : project
  const outsideScope = canPlan && policy?.projectId && policy.projectId !== scope
  const parentTitle = goals.items.find(goal => goal.id === parentId)?.title ?? parentId

  const steeringCmd = !close && !goals.pending && !attachment && mode === 'auto' && selectedTask && onSteerTask
    ? parseSteeringCommand(text)
    : null
  const lookup = !steeringCmd && !goals.pending && !attachment && mode === 'auto' && workspaceQuestion(text)
  const missingScope = Boolean(lookup && parentId && !scope)
  const question = !missingScope && lookup
  const clarify = missingScope || (!steeringCmd && !question && !goals.pending && !attachment && mode === 'auto' && needsClarification(text))
  const answered = workspaceQuestion(answer)
  const plan = goals.pending ? Boolean(goals.pending.planningConsent) : !steeringCmd && mode !== 'draft' && mode !== 'monitor' && !clarify && !question && canPlan && !outsideScope
  const action = goals.busy ? 'Saving…' : goals.pending ? 'Retry same request' : steeringCmd ? `Confirm ${steeringCmd} task` : clarify ? 'Choose a mode' : question ? 'Show answer' : plan ? 'Send for bounded planning' : 'Save goal'
  const suggestion = !project && !parentId && !goals.pending && suggestProject(text, projects)

  // Real system activity state for the Intelligence Orb
  const stale = Boolean(error || resyncRequired || connection !== 'connected')
  const activeCount = tasks.filter(t => ['in_progress', 'planning', 'retrying'].includes(t.status)).length
  const orbState: 'idle' | 'active' | 'warning' | 'stopped' = system?.emergencyStop
    ? 'stopped'
    : (stale && !import.meta.env?.VITE_SHOWCASE)
      ? 'warning'
      : activeCount > 0 && !import.meta.env?.VITE_SHOWCASE
        ? 'active'
        : 'idle'

  const autoIntentLabel = !text.trim()
    ? ''
    : steeringCmd
      ? `Steering: ${steeringCmd}`
      : question
        ? 'Workspace lookup'
        : clarify
          ? 'Mode needed'
          : mode === 'monitor'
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
    if (!file) return
    if (!ACCEPTED_EXTENSIONS.test(file.name)) {
      setAttachmentError('Unsupported file type. Attach plain text, Markdown, JSON, CSV, or source code.')
      return
    }
    if (file.size > MAX_FILE_BYTES) {
      setAttachmentError('File exceeds 32 KB text attachment limit.')
      return
    }
    try {
      const content = await file.text()
      setAttachment({ name: file.name, content: content.trim() })
    } catch {
      setAttachmentError('Could not read the selected file.')
    }
  }

  const submit = async () => {
    if (steeringCmd && onSteerTask) {
      await onSteerTask(steeringCmd)
      setDraft('')
      return
    }
    if (question) {
      setReceipt('')
      setAnswer(text)
      setDraft('')
      if (!close) setProject('')
      return
    }
    if (clarify) { document.getElementById('request-mode')?.focus(); return }
    if (import.meta.env?.VITE_SHOWCASE) return
    setAnswer('')
    try {
      const payload = goals.pending ? text : composeSubmissionText()
      const saved = await goals.submit(payload, plan, parentId ?? undefined, scope || undefined)
      setMode('auto')
      setProject(initialProject)
      setDraft('')
      setAttachment(null)
      setAttachmentError('')
      cancelFollowUp?.()
      if (close) setReceipt(saved.title)
      await Promise.all([refreshState(), refreshPlanning()])
    } catch { /* Shared state retains the exact submission for retry. */ }
  }

  const composedLength = goals.pending ? text.length : composeSubmissionText().length

  return (
    <div className="composer-workspace">
      {close && (
        <p>
          Ask about tasks or submit a new goal. {project && <>Current project · <strong>{project}</strong></>}
        </p>
      )}
      {receipt && (
        <p role="status">
          Saved · {receipt} <Link to="/" onClick={close}>Open conversation</Link>
        </p>
      )}
      {!close && !goals.selected && !answered && (
        <section className="goal-welcome" aria-labelledby="goal-heading">
          <IntelligenceOrb state={orbState} />
          <h1 id="goal-heading">What can I help with?</h1>
          <div className="welcome-pulse-strip" aria-label="Workspace pulse">
            <button type="button" onClick={() => setAnswer('What’s running?')}>
              <span className={`pulse-dot ${system?.emergencyStop ? 'stopped' : activeWorkCount > 0 ? 'active' : 'idle'}`} aria-hidden="true" />
              <span><strong>{activeWorkCount}</strong> active</span>
            </button>
            <button type="button" onClick={() => setAnswer('Daily briefing')}>
              <span><strong>{completedWorkCount}</strong> completed</span>
            </button>
            <button type="button" onClick={() => setAnswer('What needs my approval?')}>
              <span><strong>{pendingApprovalCount}</strong> approvals</span>
            </button>
            <Link to="/system" className="pulse-status-link">
              {system?.emergencyStop ? 'Emergency stop' : system?.status === 'healthy' ? 'System nominal' : 'System status'}
            </Link>
          </div>
        </section>
      )}
      {answered && (
        <div className="quick-answer">
          <div className="conversation-heading">
            <h2>{answer}</h2>
            <button onClick={() => setAnswer('')} className="secondary">Dismiss</button>
          </div>
          <WorkspaceAnswer question={answered} projectId={reply.projectId} close={close} />
        </div>
      )}

      <form id="goal-form" className="goal-composer" onSubmit={event => { event.preventDefault(); void submit() }}>
        {parentId && (
          <div className="followup-banner" role="status">
            <span>
              Following up on: <strong>{parentTitle}</strong>. {scope && <>Project: {scope}. </>}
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
            readOnly={goals.busy || Boolean(goals.pending)}
            onChange={event => setDraft(event.target.value)}
            onKeyDown={event => {
              if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
                event.preventDefault()
                if (Array.from(text.trim()).length >= 3) event.currentTarget.form?.requestSubmit()
              }
            }}
          />
        </div>

        {attachment && (
          <div className="compose-attachments">
            <span className="compose-attachment-chip">
              <NavIcon name="file" />
              {attachment.name} (untrusted text)
              <button type="button" aria-label={`Remove ${attachment.name}`} onClick={() => setAttachment(null)}>×</button>
            </span>
          </div>
        )}
        {attachmentError && <p role="alert" style={{ color: 'var(--danger)', fontSize: '0.78rem', margin: '6px 0 0' }}>{attachmentError}</p>}

        <div className="compose-toolbar">
          <div className="compose-toolbar-left">
            {!import.meta.env?.VITE_SHOWCASE && (
              <>
                <input
                  ref={fileInputRef}
                  type="file"
                  accept=".txt,.md,.markdown,.json,.csv,.ts,.tsx,.js,.jsx,.py,.yml,.yaml,.log"
                  hidden
                  onChange={event => void handleFileChange(event)}
                />
                <button
                  type="button"
                  className="compose-attach-btn"
                  aria-label="Attach text or code file"
                  title="Attach text or code file (untrusted reference data)"
                  disabled={goals.busy || Boolean(goals.pending)}
                  onClick={() => fileInputRef.current?.click()}
                >
                  <NavIcon name="paperclip" />
                  <span>Attach</span>
                </button>
              </>
            )}

            <SelectMenu
              id="request-mode"
              ariaLabel="Request mode"
              value={goals.pending ? plan ? 'auto' : 'draft' : mode}
              options={modeOptions}
              disabled={goals.busy || Boolean(goals.pending)}
              onChange={setMode}
            />

            {autoIntentLabel && <span className="compose-intent-pill">{autoIntentLabel}</span>}

            {(text || project) && !parentId && !import.meta.env?.VITE_SHOWCASE && (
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
                  disabled={Boolean(goals.pending) || goals.busy}
                  value={scope ?? ''}
                  onChange={event => setProject(event.target.value)}
                />
                <datalist id="project-ids">{projects.map(id => <option key={id} value={id} />)}</datalist>
              </label>
            )}
          </div>

          <div className="compose-toolbar-right">
            {text && <small className="muted" style={{ fontSize: '0.72rem' }}>{composedLength.toLocaleString()} / 2,000</small>}
            <button
              className="primary compose-send-btn"
              disabled={(import.meta.env?.VITE_SHOWCASE && !question) || goals.busy || Array.from(text.trim()).length < 3}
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
                  : import.meta.env?.VITE_SHOWCASE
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
        {suggestion && !import.meta.env?.VITE_SHOWCASE && (
          <button className="link-button" onClick={() => setProject(suggestion)}>Use project {suggestion}</button>
        )}
      </div>

      {(!goals.selected || close) && !parentId && !goals.pending && !project && !text && mode === 'auto' && (
        <div className="goal-starters" aria-label="Workspace questions">
          {starters.map(starter => (
            <button key={starter.label} disabled={goals.busy} onClick={() => setAnswer(starter.label)} title={starter.sub}>
              <NavIcon name={starter.icon} />
              <span>{starter.label}</span>
            </button>
          ))}
        </div>
      )}

      {!close && <GoalPlanningControls />}

      {goals.error && (
        <div className="goal-error" role="alert">
          <strong>{goals.pending ? 'Submission could not be confirmed' : 'Conversation unavailable'}</strong>
          <p>{goals.error}</p>
          {goals.pending && (
            <p>Your original request and retry key are retained. Retry this same request to recover its outcome without creating duplicate work.</p>
          )}
        </div>
      )}
    </div>
  )
}
