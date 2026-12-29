import { useState, type ReactNode } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { useAppStore } from '../state/AppStore'
import { briefingPeriod, reminderTime, summarizeWorkspace } from '../state/productivityView'
import { projectTitle } from '../state/projectVisual'
import { projectGroups } from '../state/projects'
import { reminderKinds } from '../state/useRemindersState'
import { taskLabel } from '../state/workspaceQuestions'

function BriefingGroup({ title, items }: { title: string; items: ReactNode[] | null }) {
  return <details open={Boolean(items?.length)}>
    <summary>{title} {items ? `(${items.length})` : '· Unavailable'}</summary>
    {items?.length ? <ul>{items}</ul> : items ? <p>None in this view.</p> : null}
  </details>
}

export function InboxBriefing() {
  const { tasks, approvals, results, reminders, system, lastSync, error, resyncRequired, selectTask, refresh } = useAppStore()
  const [period, setPeriod] = useState<'today' | 'yesterday' | 'week'>('today')
  const [params, setParams] = useSearchParams()
  const project = params.get('project') ?? ''
  const ready = Boolean(lastSync && !error && !resyncRequired)
  const reviewReady = Boolean(results.loaded && results.actorId && !results.loading)
  const now = Date.parse(reminders?.data?.asOf ?? lastSync ?? '')
  const summary = summarizeWorkspace({
    tasks, approvals, reminders: reminders?.data?.items ?? [],
    reviews: reviewReady ? results.items : [], accepted: reviewReady ? results.artifacts : [],
    project, now, period: briefingPeriod(now, period), includeDemo: Boolean(import.meta.env.VITE_SHOWCASE),
  })
  const taskItems = (items: typeof tasks) => ready ? items.map(task =>
    <li key={task.id}><button className="link-button" onClick={() => selectTask(task.id)}>{taskLabel(task.title)}</button>
      {' · '}{task.priority} · {task.status.replaceAll('_', ' ')}</li>) : null
  const reminderItems = (items: typeof summary.overdue) => reminders?.data ? items.map(item =>
    <li key={item.id}><Link to={`/inbox?view=reminders&reminder=${encodeURIComponent(item.id)}`}>{item.title}</Link>{' · '}{reminderKinds[item.kind]}{' · '}
      {new Date(reminderTime(item)).toLocaleString(undefined, { timeZone: item.timeZone })} ({item.timeZone})</li>) : null

  return <section className="inbox-briefing-card inbox-productivity" aria-label="Daily briefing">
    <div className="inbox-productivity-header">
      <h2>Daily briefing</h2>
      <button type="button" className="secondary" onClick={() => {
        void refresh()
        void results.refresh()
        void reminders?.reload()
      }}>Refresh briefing</button>
    </div>
    <div className="inbox-productivity-actions">
      <label>Review period <select value={period} onChange={event => setPeriod(event.target.value as typeof period)}>
        <option value="today">Today</option><option value="yesterday">Yesterday</option><option value="week">Last 7 calendar days</option>
      </select></label>
      <label>Project <select value={project} onChange={event => setParams(event.target.value ? { view: 'briefing', project: event.target.value } : { view: 'briefing' })}>
        <option value="">All projects and unassigned</option>
        {[...projectGroups(tasks).keys()].filter(Boolean).map(id => <option key={id} value={id}>{projectTitle(id)}</option>)}
      </select></label>
    </div>
    <p className="muted">Review period applies to completed tasks and accepted results. Dates use this browser’s time zone for the period and each reminder’s time zone for its display.</p>
    {system?.status === 'degraded' && <p role="status"><Link to="/system">System health is degraded</Link></p>}
    {system?.recoveryRequired && <p role="status"><Link to="/system">Workflow recovery is required</Link></p>}
    {Boolean(system?.outboxExhaustedCount) && <p role="status"><Link to="/system">Events require delivery recovery</Link></p>}
    <BriefingGroup title="Overdue reminders and commitments" items={reminderItems(summary.overdue)} />
    <BriefingGroup title="Pending approvals" items={ready ? summary.approvals.map(item =>
      <li key={item.id}><Link to={`/approvals?id=${encodeURIComponent(item.id)}`}>{taskLabel(item.title)}</Link></li>) : null} />
    <BriefingGroup title="Blocked or failed tasks" items={taskItems(summary.blocked)} />
    <BriefingGroup title="Results awaiting review" items={reviewReady && (!project || ready) ? summary.reviews.map(item =>
      <li key={item.execution.executionId}><Link to={`/inbox?exec=${encodeURIComponent(item.execution.executionId)}`}>{taskLabel(item.taskTitle)}</Link></li>) : null} />
    <BriefingGroup title="Upcoming reminders and deadlines" items={reminderItems(summary.upcoming)} />
    <BriefingGroup title="Open tasks" items={taskItems(summary.open)} />
    <BriefingGroup title="Tasks completed in period" items={taskItems(summary.completed)} />
    <BriefingGroup title="Results accepted in period" items={reviewReady && (!project || ready) ? summary.accepted.map(item =>
      <li key={item.id}><Link to={`/library?artifact=${encodeURIComponent(item.id)}`}>{taskLabel(item.name)}</Link></li>) : null} />
  </section>
}
