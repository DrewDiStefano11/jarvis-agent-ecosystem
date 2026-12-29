import { useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { useAppStore } from '../state/AppStore'
import { formatReminderTime, supportsReminderZone } from '../state/productivityView'
import { projectTitle } from '../state/projectVisual'
import { projectGroups } from '../state/projects'
import { reminderKinds, type Reminder, type ReminderInput } from '../state/useRemindersState'

export function InboxReminders() {
  const { reminders, tasks, selectTask } = useAppStore()
  const [params] = useSearchParams()
  const requested = params.get('reminder')
  const [project, setProject] = useState('')
  const [draft, setDraft] = useState<ReminderInput | null>(null)
  const [editing, setEditing] = useState<Reminder | null>(null)
  const [showHistory, setShowHistory] = useState(false)
  const [snoozeMinutes, setSnoozeMinutes] = useState(60)
  const identifier = useRef<string | null>(null)
  const projects = [...projectGroups(tasks).keys()].filter(Boolean)

  if (!reminders) return null
  const { data, readError, writeError, busy, save, act } = reminders
  const now = Date.parse(data?.asOf ?? '')
  const rows = (data?.items ?? [])
    .filter(item => (!requested || item.id === requested) && (!project || requested || item.projectId === project))
    .filter(item => requested || showHistory || ['active', 'paused'].includes(item.state))
    .sort((a, b) => Date.parse(a.snoozedUntil ?? a.dueAt) - Date.parse(b.snoozedUntil ?? b.dueAt))
  const change = (patch: Partial<ReminderInput>) => setDraft(current => current && { ...current, ...patch })

  function open(item?: Reminder) {
    setEditing(item ?? null)
    identifier.current = item?.id ?? crypto.randomUUID()
    setDraft(item ? {
      title: item.title, kind: item.kind, localTime: item.localTime,
      timeZone: item.timeZone, recurrence: item.recurrence, taskId: item.taskId, projectId: item.projectId,
    } : {
      title: '', kind: 'reminder', localTime: '', timeZone: Intl.DateTimeFormat().resolvedOptions().timeZone,
      recurrence: 'once', taskId: null, projectId: null,
    })
  }

  const invalidZone = Boolean(draft?.timeZone && !supportsReminderZone(draft.timeZone))

  return (
    <section className="inbox-briefing-card inbox-productivity" aria-label="Reminders and commitments">
      <div className="inbox-productivity-header">
        <h2>Reminders and commitments</h2>
        <button type="button" className="secondary" disabled={!data || busy} onClick={() => open()}>Add reminder</button>
      </div>
      {(readError || writeError) && <p role="alert">{readError || writeError}</p>}
      {readError && <button type="button" className="secondary" onClick={() => void reminders.reload()}>Retry</button>}
      {draft && (
        <form className="inbox-productivity-form" onSubmit={async event => {
          event.preventDefault()
          if (!invalidZone && identifier.current && await save(draft, identifier.current, editing?.version)) setDraft(null)
        }}>
          <label>Title<input required maxLength={200} value={draft.title} onChange={event => change({ title: event.target.value })} /></label>
          <label>Kind<select value={draft.kind} onChange={event => change({ kind: event.target.value as ReminderInput['kind'] })}>
            {Object.entries(reminderKinds).map(([kind, label]) => <option key={kind} value={kind}>{label}</option>)}
          </select></label>
          <label>Due date and time<input required type="datetime-local" step="1" value={draft.localTime} onChange={event => change({ localTime: event.target.value })} /></label>
          <label>Time zone<input required maxLength={100} value={draft.timeZone} aria-invalid={invalidZone} onChange={event => change({ timeZone: event.target.value })} />
            {invalidZone && <small role="alert">Choose a time zone supported by this browser, such as UTC.</small>}
          </label>
          <label>Repeat<select value={draft.recurrence} onChange={event => change({ recurrence: event.target.value as ReminderInput['recurrence'] })}>
            <option value="once">Once</option><option value="daily">Daily</option><option value="weekly">Weekly</option>
          </select></label>
          <label>Linked task<select value={draft.taskId ?? ''} onChange={event => {
            const task = tasks.find(item => item.id === event.target.value)
            change({ taskId: task?.id ?? null, projectId: task?.projectId ?? null })
          }}>
            <option value="">No linked task</option>
            {draft.taskId && !tasks.some(task => task.id === draft.taskId) && <option value={draft.taskId}>Unavailable linked task</option>}
            {tasks.map(task => <option key={task.id} value={task.id}>{task.title}</option>)}
          </select></label>
          <label>Project<select disabled={Boolean(draft.taskId)} value={draft.projectId ?? ''} onChange={event => change({ projectId: event.target.value || null })}>
            <option value="">No project</option>
            {draft.projectId && !projects.includes(draft.projectId) && <option value={draft.projectId}>{projectTitle(draft.projectId)}</option>}
            {projects.map(id => <option key={id} value={id}>{projectTitle(id)}</option>)}
          </select></label>
          <div className="inbox-productivity-actions">
            <button type="submit" className="primary" disabled={busy || invalidZone}>Save reminder</button>
            <button type="button" className="secondary" disabled={busy} onClick={() => setDraft(null)}>Close editor</button>
          </div>
        </form>
      )}
      {!data && !readError && <p role="status">Loading reminders…</p>}
      {data && <>
        <div className="inbox-productivity-actions">
          {requested ? <Link to="/inbox?view=reminders">Show all reminders</Link> :
            <label>Reminder project <select value={project} onChange={event => setProject(event.target.value)}>
              <option value="">All projects and unassigned</option>
              {projects.map(id => <option key={id} value={id}>{projectTitle(id)}</option>)}
            </select></label>}
          <label><input type="checkbox" checked={showHistory} onChange={event => setShowHistory(event.target.checked)} /> Show reminder history</label>
          <label>Snooze for <select value={snoozeMinutes} onChange={event => setSnoozeMinutes(Number(event.target.value))}>
            <option value={15}>15 minutes</option><option value={60}>1 hour</option><option value={1440}>1 day</option>
          </select></label>
        </div>
        {rows.length === 0 && <p>No reminders in this view.</p>}
        <ul className="inbox-productivity-list">
          {rows.map(item => {
            const due = Date.parse(item.snoozedUntil ?? item.dueAt)
            const active = item.state === 'active'
            const pending = active || item.state === 'paused'
            const status = !active ? item.state : due <= now ? 'Overdue' : item.snoozedUntil ? 'Snoozed' : 'Upcoming'
            const time = formatReminderTime(item.snoozedUntil ?? item.dueAt, item.timeZone)
            return <li key={item.id}>
              <strong>{item.title}</strong>
              <div>{reminderKinds[item.kind]} · {status} · {item.recurrence === 'once' ? '' : `${item.recurrence} · `}<time dateTime={item.snoozedUntil ?? item.dueAt}>{time}</time></div>
              {item.snoozedUntil && <div>Original due time {formatReminderTime(item.dueAt, item.timeZone)}</div>}
              <div className="inbox-productivity-actions">
                {item.taskId && <button type="button" className="link-button" onClick={() => selectTask(item.taskId)}>Open linked task</button>}
                {item.projectId && <Link to={`/projects?id=${encodeURIComponent(item.projectId)}`}>{projectTitle(item.projectId)}</Link>}
                {pending && <>
                  <button type="button" disabled={busy} onClick={() => open(item)}>Edit / reschedule</button>
                  <button type="button" disabled={busy} onClick={() => void act(item, 'cancel')}>Cancel reminder</button>
                </>}
                {active && <>
                  <button type="button" disabled={busy} onClick={() => void act(item, 'complete')}>Complete</button>
                  <button type="button" disabled={busy} onClick={() => void act(item, 'dismiss')}>Dismiss</button>
                  {due <= now && <button type="button" disabled={busy} onClick={() => void act(item, 'snooze', snoozeMinutes)}>Snooze</button>}
                </>}
                {pending && item.recurrence !== 'once' && <button type="button" disabled={busy} onClick={() => void act(item, active ? 'pause' : 'resume')}>
                  {active ? 'Pause recurrence' : 'Resume recurrence'}
                </button>}
              </div>
            </li>
          })}
        </ul>
      </>}
    </section>
  )
}
