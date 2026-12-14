import { isSeededGoal } from '../state/goalProvenance'
import { Link } from 'react-router-dom'
import { useAppStore } from '../state/AppStore'
import { matchesQuestion, type Question } from '../state/workspaceQuestions'

const labels = { completed: 'Completed tasks', approvals: 'Pending approvals', active: 'Tasks in progress', queued: 'Queued task records', blocked: 'Tasks blocked by dependencies', failed: 'Failed tasks' }

export function WorkspaceAnswer({ question, close, projectId }: { question: Question; projectId?: string; close?: () => void }) {
  const { tasks, approvals, selectTask, connection, resyncRequired, error, lastSync } = useAppStore()
  const stale = connection !== 'connected' || resyncRequired || error
  const scoped = projectId ? tasks.filter(task => task.projectId === projectId) : tasks
  const ids = new Set(scoped.map(task => task.id))
  const records = question === 'approvals'
    ? approvals.filter(item => item.status === 'pending' && (!projectId || ids.has(item.taskId)))
    : typeof question === 'object'
      ? scoped.filter(item => item.id.toLowerCase() === question.search ||
        item.title.toLowerCase().replaceAll('’', "'").includes(question.search))
      : scoped.filter(item => matchesQuestion(item, question))
  return <section className="workspace-answer" aria-live="polite">
    <strong>{projectId && <>{projectId} · </>}{typeof question === 'object' ? 'Matching tasks' : labels[question]} · {records.length}</strong>
    <p>{stale && !import.meta.env.VITE_SHOWCASE && 'Last-known data may be outdated. '}Loaded records include simulations. {question === 'queued' && 'Saved drafts can be queued without execution.'} {lastSync && !import.meta.env.VITE_SHOWCASE && <>Synced {new Date(lastSync).toLocaleTimeString()}.</>}</p>
    {typeof question === 'object' && !records.length && <p>Try the task ID or part of its title.</p>}
    {records.length > 5 && <p>Showing five matches. Open the full list for more.</p>}
    {records.slice(0, 5).map(item => <button key={item.id} type="button" onClick={() => {
      close?.()
      selectTask('taskId' in item ? item.taskId : item.id)
    }}>{item.title} <small>{isSeededGoal('taskId' in item ? item.taskId : item.id) && 'Demo · '}{item.status.replaceAll('_', ' ')}</small>
      {typeof question === 'object' && 'statusMessage' in item && <span>{item.statusMessage}</span>}
    </button>)}
    {projectId && scoped.length > 0 && <Link to={'/projects?id=' + encodeURIComponent(projectId)} onClick={close}>Open project →</Link>}
    <Link to={question === 'approvals' ? '/approvals' : '/tasks'} onClick={close}>View all {question === 'approvals' ? 'approvals' : 'tasks'} →</Link>
  </section>
}
