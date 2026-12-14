import { Link } from 'react-router-dom'
import { useEffect, useState } from 'react'
import { projectGroups, suggestProject } from '../state/projects'
import { needsClarification, workspaceQuestion } from '../state/workspaceQuestions'
import { WorkspaceAnswer } from './WorkspaceAnswer'
import { NavIcon } from './NavIcon'
import { GoalPlanningControls } from './GoalPlanningControls'
import { useAppStore } from '../state/AppStore'
import '../styles/home.css'

const starters = [
  { icon: 'activity', label: 'What’s running?' },
  { icon: 'approvals', label: 'What needs my approval?' },
  { icon: 'tasks', label: 'What’s queued?' },
]

function Orbit() {
  return <div className="orbit" aria-hidden="true">
    {Array.from({ length: 14 }, (_, i) => <i key={i} style={{
      transform: 'rotate(' + (i * 37) + 'deg) scaleY(' + (0.32 + i * 0.052) + ')',
      opacity: i % 3 === 0 ? 0.9 : 0.38,
    }}/>)}
  </div>
}


interface Props {
  continuingId?: string | null
  cancelFollowUp?: () => void
  initialProject?: string
  close?: () => void
}

export function GoalComposer({ continuingId, cancelFollowUp, initialProject = '', close }: Props) {
  const { goals, tasks, refresh: refreshState } = useAppStore()
  const { refresh: refreshPlanning } = goals.planning
  useEffect(() => { void refreshPlanning() }, [refreshPlanning])
  const selectedId = goals.selected?.id
  const selectedTask = tasks.find(task => task.id === goals.selected?.taskId)
  const [receipt, setReceipt] = useState('')
  const [draft, setDraft] = useState('')
  const [mode, setMode] = useState('auto')
  const [reply, setReply] = useState({ text: '', projectId: '', goalId: goals.selected?.id })
  const answer = reply.goalId === goals.selected?.id ? reply.text : ''
  const setAnswer = (value: string) => setReply({ text: value, projectId: scope ?? '', goalId: goals.selected?.id })
  const [project, setProject] = useState(initialProject)
  const projects = [...projectGroups(tasks).keys()].filter(Boolean)
  const policy = goals.planning.policy
  const canPlan = Boolean(policy?.enabled && policy.expiresAt && !policy.unavailableReason && policy.admittedGoals < policy.maximumGoals)
  const text = goals.pending?.request ?? draft
  const parentId = goals.pending ? goals.pending.continuedFromGoalId : continuingId === selectedId ? continuingId : null
  const scope = goals.pending ? goals.pending.projectId : parentId ? selectedTask?.projectId : project
  const outsideScope = canPlan && policy?.projectId && policy.projectId !== scope
  const parentTitle = goals.items.find(goal => goal.id === parentId)?.title ?? parentId
  const lookup = !goals.pending && mode === 'auto' && workspaceQuestion(text)
  const missingScope = Boolean(lookup && parentId && !scope)
  const question = !missingScope && lookup
  const clarify = missingScope || (!question && !goals.pending && mode === 'auto' && needsClarification(text))
  const answered = workspaceQuestion(answer)
  const plan = goals.pending ? Boolean(goals.pending.planningConsent) : mode !== 'draft' && !clarify && !question && canPlan && !outsideScope
  const action = goals.busy ? 'Saving…' : goals.pending ? 'Retry same request' : clarify ? 'Choose a mode' : question ? 'Show answer' : plan ? 'Send for bounded planning' : 'Save goal'
  const suggestion = !project && !parentId && !goals.pending && suggestProject(text, projects)
  const submit = async () => {
    if (question) {
      setReceipt('')
      setAnswer(text)
      setDraft('')
      if (!close) setProject('')
      return
    }
    if (clarify) { document.getElementById('request-mode')?.focus(); return }
    if (import.meta.env.VITE_SHOWCASE) return
    setAnswer('')
    try {
      const saved = await goals.submit(text, plan, parentId ?? undefined, scope || undefined)
      setMode('auto')
      setProject(initialProject)
      setDraft('')
      cancelFollowUp?.()
      if (close) setReceipt(saved.title)
      await Promise.all([refreshState(), refreshPlanning()])
    } catch { /* Shared state retains the exact submission for retry. */ }
  }
  return <div className="composer-workspace">
    {close && <p>Ask about tasks or submit a new goal. {project && <>Current project · <strong>{project}</strong></>}</p>}
    {receipt && <p role="status">Saved · {receipt} <Link to="/" onClick={close}>Open conversation</Link></p>}
    {!close && !goals.selected && !answered && <section className="goal-welcome" aria-labelledby="goal-heading">
      <Orbit/><h1 id="goal-heading">What can I help with?</h1>
    </section>}
    {answered && <div className="quick-answer">
      <div className="conversation-heading"><h2>{answer}</h2><button onClick={() => setAnswer('')} className="secondary">Dismiss</button></div>
      <WorkspaceAnswer question={answered} projectId={reply.projectId} close={close}/>
    </div>}
    <form id="goal-form" className="goal-composer" onSubmit={event => { event.preventDefault(); void submit() }}>
      {parentId && <p role="status">Following up on: {parentTitle}. {scope && <>Project: {scope}. </>} Earlier requests provide bounded context; this creates separate work with its own planning consent. {!goals.pending && <button type="button" className="link-button" onClick={() => cancelFollowUp?.()}>Start as a new goal instead</button>}</p>}
      <div className="compose-line">
        <textarea id="goal-request" aria-label="Describe your goal" aria-describedby="submission-scope"
          placeholder="Ask about your tasks or describe a goal…" value={text} maxLength={2000}
          rows={1} readOnly={goals.busy || Boolean(goals.pending)} onChange={event => setDraft(event.target.value)}
          onKeyDown={event => {
            if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
              event.preventDefault()
              if (Array.from(text.trim()).length >= 3) event.currentTarget.form?.requestSubmit()
            }
          }}/>
        <select id="request-mode" aria-label="Request mode" value={goals.pending ? plan ? 'auto' : 'draft' : mode}
          disabled={goals.busy || Boolean(goals.pending)} onChange={event => setMode(event.target.value)}>
          <option value="auto">Automatic</option><option value="goal">Goal</option><option value="draft">Draft only</option>
        </select>
        <button className="primary" disabled={(import.meta.env.VITE_SHOWCASE && !question) || goals.busy || Array.from(text.trim()).length < 3} type="submit"
          aria-label={action} title={action}><NavIcon name="send"/></button>
      </div>
    </form>
    <div className="draft-policy" id="submission-scope" aria-live="polite">
      <span>{goals.pending && !goals.busy && 'Retry same request · '}{missingScope ? 'This follow-up has no known project. Start a new request for a workspace-wide lookup.' : clarify ? 'I can check task status and approvals here. Try “Status of” plus a task title, or choose Goal to submit work.' : question ? 'Read-only workspace answer · No task or model request' : import.meta.env.VITE_SHOWCASE ? 'Sample data · Try a workspace question below. Saving is disabled.' : plan ? 'Send for bounded planning · Review required before any workspace action' : !goals.pending && outsideScope && mode !== 'draft' ? 'Draft only · Planning is limited to ' + policy?.projectId : 'Save goal as a draft · No execution'}</span>
      {(text || project) && !parentId && !import.meta.env.VITE_SHOWCASE &&
        <label className="goal-project">Project
          <input aria-label="Goal project ID" list="project-ids" placeholder="Optional ID" maxLength={120}
            form="goal-form" pattern="[A-Za-z0-9][A-Za-z0-9._:\-]{0,119}"
            title="Start with a letter or number. Use letters, numbers, periods, underscores, colons or hyphens."
            disabled={Boolean(goals.pending) || goals.busy} value={scope ?? ''} onChange={event => setProject(event.target.value)}/>
          <datalist id="project-ids">{projects.map(id => <option key={id} value={id}/>)}</datalist>
        </label>}
      {suggestion && !import.meta.env.VITE_SHOWCASE && <button className="link-button"
        onClick={() => setProject(suggestion)}>Use project {suggestion}</button>}
      {text && <small>{text.length.toLocaleString()} / 2,000 · Shift + Enter for a new line</small>}
    </div>
    {(!goals.selected || close) && !parentId && !goals.pending && !project && !text && mode === 'auto' && <div className="goal-starters" aria-label="Workspace questions">
      {starters.map(starter => <button key={starter.label} disabled={goals.busy} onClick={() => setAnswer(starter.label)}>
        <NavIcon name={starter.icon}/>{starter.label}
      </button>)}
    </div>}
    {!close && <GoalPlanningControls/>}
    {goals.error && <div className="goal-error" role="alert"><strong>{goals.pending ? 'Submission could not be confirmed' : 'Conversation unavailable'}</strong><p>{goals.error}</p>{goals.pending && <p>Your original request and retry key are retained. Retry this same request to recover its outcome without creating duplicate work.</p>}</div>}
  </div>
}
