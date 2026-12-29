import { useState } from 'react'
import { post } from '../api/client'
import { useAppStore } from '../state/AppStore'
import { useLocalPrefs } from '../state/preferences'
import { groupNotifications } from '../state/productivityView'
import { projectTitle } from '../state/projectVisual'
import { projectGroups } from '../state/projects'
import type { Notification } from '../types/contracts'

const category = (level: string) => ({
  info: 'Information', success: 'Completed activity', warning: 'Warning', error: 'Error',
})[level] ?? 'Activity'

export function InboxActivity() {
  const { tasks, notifications, selectTask, refresh, lastSync, error, resyncRequired } = useAppStore()
  const { prefs, updatePrefs } = useLocalPrefs()
  const [filter, setFilter] = useState('all')
  const [project, setProject] = useState('')
  const [pending, setPending] = useState(false)
  const [feedback, setFeedback] = useState('')
  const ready = Boolean(lastSync && !error && !resyncRequired)
  const scope = new Set(tasks.filter(task => task.projectId === project).map(task => task.id))
  const groups = groupNotifications(notifications.filter(item => {
    const informational = ['info', 'success'].includes(item.level)
    if (!informational) return true
    return prefs.inboxShowInformational && (filter === 'all' || !item.isRead) &&
      (!project || (item.taskId !== null && scope.has(item.taskId)))
  }), prefs.inboxGroupActivity)

  async function acknowledge(item: Notification) {
    setPending(true)
    setFeedback('')
    try {
      await post(`/api/notifications/${encodeURIComponent(item.id)}/read`)
      await refresh(() => setFeedback('Read status was saved. Refresh Inbox to see the latest state.'))
    } catch {
      setFeedback('Could not mark the activity as read.')
    } finally {
      setPending(false)
    }
  }

  function record(item: Notification) {
    return <div className="inbox-productivity-actions">
      <time dateTime={item.createdAt}>{new Date(item.createdAt).toLocaleString()}</time>
      {item.taskId && <button type="button" className="link-button" onClick={() => selectTask(item.taskId)}>Open linked task</button>}
      {item.isRead ? <span>Read</span> : <button type="button" disabled={pending} onClick={() => void acknowledge(item)}>Mark read</button>}
    </div>
  }

  return <section className="inbox-briefing-card inbox-productivity" aria-label="Recorded notifications">
    <h2>Activity notifications</h2>
    <div className="inbox-productivity-actions">
      <label><input type="checkbox" checked={prefs.inboxGroupActivity} onChange={event => updatePrefs({ inboxGroupActivity: event.target.checked })} /> Group repeated activity</label>
      <label><input type="checkbox" checked={prefs.inboxShowInformational} onChange={event => updatePrefs({ inboxShowInformational: event.target.checked })} /> Show informational activity</label>
      <label>Informational state <select value={filter} onChange={event => setFilter(event.target.value)}>
        <option value="all">All</option><option value="unread">Unread</option>
      </select></label>
      <label>Informational projects <select value={project} onChange={event => setProject(event.target.value)}>
        <option value="">All projects and unassigned</option>
        {[...projectGroups(tasks).keys()].filter(Boolean).map(id => <option key={id} value={id}>{projectTitle(id)}</option>)}
      </select></label>
    </div>
    {feedback && <p role="status">{feedback}</p>}
    {!ready ? <p>Recorded notifications are unavailable.</p> : groups.length === 0 ? <p>No notifications in this view.</p> :
      <ul className="inbox-productivity-list">
        {groups.map(group => {
          const [first] = group
          return <li key={first.id}>
            <strong>{category(first.level)} · {first.title}</strong>
            <p>{first.message}</p>
            {group.length === 1 ? record(first) : <details>
              <summary>{group.length} records · {group.filter(item => !item.isRead).length} unread</summary>
              <ul>{group.map(item => <li key={item.id}>{record(item)}</li>)}</ul>
            </details>}
          </li>
        })}
      </ul>}
  </section>
}
