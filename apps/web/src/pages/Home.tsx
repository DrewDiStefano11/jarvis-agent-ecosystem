import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { GoalComposer } from '../components/GoalComposer'
import { subjectFor } from '../state/projects'
import { NavIcon } from '../components/NavIcon'
import { PlanningOutput } from '../components/PlanningOutput'
import '../styles/results.css'
import { useAppStore } from '../state/AppStore'
import '../styles/home.css'

export function Home() {
  const { goals, tasks, results, selectTask, refresh: refreshState } = useAppStore()
  const [subject, setSubject] = useState('')
  const [filter, setFilter] = useState('')
  const [continuingId, setContinuingId] = useState<string | null>(null)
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
  const status = !goals.selected?.planning ? 'Saved draft' : selectedTask?.status === 'under_review' ? 'Awaiting your review' : selectedTask?.status === 'completed' ? 'Accepted planning output' : selectedTask?.status?.replaceAll('_', ' ') ?? 'Planning request saved'
  const projectByTask = new Map(tasks.map(task => [task.id, task.projectId]))
  const conversations = goals.items.map(goal => {
    const content = goal.messages.map(message => message.content).join(' ')
    return { goal, content, topic: subjectFor(content), projectId: projectByTask.get(goal.taskId) }
  })
  const topics = [...new Set(conversations.map(item => item.topic))].sort()
  const visible = conversations.filter(({ goal, content, topic, projectId }) =>
    (!subject || topic === subject) && [goal.title, content, topic, projectId]
      .join(' ').toLowerCase().includes(filter.trim().toLowerCase()))
  return <div className="conversation-home">
    <GoalComposer key={selectedId ?? 'new'} continuingId={continuingId} cancelFollowUp={() => setContinuingId(null)}/>
    {goals.selected && <section className="saved-conversation" aria-labelledby="conversation-heading"><div className="conversation-heading"><h2 id="conversation-heading">{goals.selected.title}</h2><button className="secondary" onClick={() => { goals.newConversation(); setContinuingId(null) }}>New conversation</button></div>{goals.selected.historyTruncated && <p>Showing the eight most recent earlier requests. Open an earlier request to continue browsing its history.</p>}{goals.selected.previousGoals?.map(previous => <article className="conversation-message" key={previous.id}><span>Earlier request</span><p>{previous.request}</p><button className="link-button" onClick={() => { setContinuingId(null); void goals.open(previous.id) }}>Open earlier request</button></article>)}{goals.selected.messages.map(message => <article className="conversation-message" key={message.id}><span>You</span><p>{message.content}</p></article>)}<button className="secondary" disabled={goals.busy || Boolean(goals.pending)} onClick={() => { setContinuingId(goals.selected!.id); document.getElementById('goal-request')?.focus() }}>Follow up on this request</button><article className="goal-receipt"><div><span className="draft-badge">{status}</span><h3>Request preserved</h3><p>{goals.selected.planning ? 'One linked task and its captured planning scope hold this request.' : 'One linked task holds this draft. Saving it did not start a model request.'}</p>{selectedTask && <p className="task-status">Task status: {selectedTask.status.replaceAll('_', ' ')} · {selectedTask.statusMessage}</p>}</div><button className="secondary" onClick={() => selectTask(goals.selected!.taskId)}>Open linked task<NavIcon name="next"/></button></article>{selectedTask?.projectId && <Link to={'/projects?id=' + encodeURIComponent(selectedTask.projectId)}>Open project · {selectedTask.projectId}</Link>}</section>}
    {plannedTask && <section className="home-saved-output" aria-label="Saved goal work">
      {admission && <details><summary>Planning record</summary><p>Native state: {admission.state.replaceAll('_', ' ')}</p></details>}
      {admission?.errorCode && <p role="alert">Planning is blocked: {admission.errorCode.replaceAll('_', ' ')}. The saved request remains available.</p>}
      <div className="result-actions"><button className="secondary" onClick={() => { void refreshState(); void inspect(goals.selected!.id); if (results.actorId) void loadTask(plannedTask) }}>Refresh saved work</button>{admission && ['not_admitted', 'created', 'blocked'].includes(admission.state) && <button className="secondary" disabled={goals.planning.busy} onClick={() => void goals.planning.retry(goals.selected!.id)}>Retry captured planning admission</button>}<Link to="/inbox">Open Inbox →</Link></div>
      {!results.actorId && selectedTask?.result && <section className="reviewer-setup"><h3>Saved output is ready</h3><p>Enable the separate local reviewer to read and decide saved results. This does not grant execution permission.</p><button className="secondary" disabled={results.busy} onClick={() => void results.setup()}>Enable local result review</button></section>}
      {results.error && <p role="alert">{results.error}</p>}
      {execution?.result && <><h3>Saved planning output</h3><PlanningOutput result={execution.result}/><div className="result-actions"><Link to="/inbox">{selectedTask?.status === 'under_review' ? 'Review this output in Inbox →' : 'Open review history →'}</Link>{selectedTask?.status === 'completed' && <Link to="/library">Open accepted output in Library →</Link>}</div></>}
    </section>}
    <section className="recent-conversations" aria-labelledby="recent-goals-heading">
      <div className="conversation-heading">
        <h2 id="recent-goals-heading">Recent conversations</h2>
        {goals.items.length > 0 && <>
          <input type="search" aria-label="Filter conversations" placeholder="Search conversations" value={filter} onChange={event => setFilter(event.target.value)}/>
          <select aria-label="Filter by suggested topic" value={subject} onChange={event => setSubject(event.target.value)}>
            <option value="">All topics</option>
            {topics.map(topic => <option key={topic}>{topic}</option>)}
            {subject && !topics.includes(subject) && <option>{subject}</option>}
          </select>
        </>}
        <button className="link-button" disabled={goals.loading} onClick={() => void goals.refresh()}>{goals.loading ? 'Loading…' : 'Refresh'}</button>
      </div>
      {goals.historyError && <p role="alert">{goals.historyError}</p>}
      {!goals.loading && !goals.items.length && !goals.historyError && <div className="conversation-empty">
        <NavIcon name="activity"/><p>Your saved requests will appear here.</p>
      </div>}
      {(filter || subject) && !visible.length && <p>No matches in loaded conversations.</p>}
      <ul>{visible.map(({ goal, topic, projectId }) => <li key={goal.id}>
        <button aria-current={goal.id === goals.selected?.id ? 'true' : undefined} onClick={() => {
          setContinuingId(null); void goals.open(goal.id); window.scrollTo(0, 0)
        }}>
          <span><strong>{goal.title}</strong>
            <small>{projectId && <>{projectId} · </>}{topic} · {goal.planning ? 'Bounded planning' : 'Draft intake'}</small>
          </span>
          <time dateTime={goal.createdAt}>{new Date(goal.createdAt).toLocaleDateString()}</time><NavIcon name="next"/>
        </button>
      </li>)}</ul>
      {goals.hasOlder && <button className="secondary" disabled={goals.loading || goals.busy} onClick={() => void goals.loadOlder()}>Load older conversations</button>}
    </section>
    <footer className="home-footer"><Link to="/mission-control">Open Mission Control</Link><span>Inspect existing work and system health</span></footer>
  </div>
}
