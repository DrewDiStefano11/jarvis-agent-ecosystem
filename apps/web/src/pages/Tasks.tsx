import { lazy, Suspense, useState } from 'react'
import { motion, useReducedMotion } from 'motion/react'
import { useSearchParams } from 'react-router-dom'
import { useAppStore } from '../state/AppStore'
import { projectTitle } from '../state/projectVisual'
import { TaskIndex } from '../components/TaskIndex'
import { TaskCreateForm } from '../components/TaskCreateForm'
import { ActionDrawer } from '../components/ActionDrawer'
import { NavIcon } from '../components/NavIcon'

const Planning = lazy(() => import('./Runtime').then(module => ({ default: module.Runtime })))
const ApprovalInbox = lazy(() => import('./Approvals').then(module => ({ default: module.Approvals })))

const terminalStatuses = new Set(['completed', 'failed', 'cancelled'])

export function Tasks() {
  const reducedMotion = useReducedMotion()
  const { tasks, agents, selectTask, selectAgent, runtime, system, loading, approvals, connection, error, resyncRequired, refresh } = useAppStore()
  const [searchParams, setSearchParams] = useSearchParams()
  const projectFilter = searchParams.get('project') ?? ''
  const agentFilter = searchParams.get('agent') ?? ''
  const taskParam = searchParams.get('task') ?? ''
  const viewParam = searchParams.get('view') ?? ''
  const filteredProjectTitle = projectFilter ? projectTitle(projectFilter) : ''
  const clearProjectFilter = () => {
    const next = new URLSearchParams(searchParams)
    next.delete('project')
    setSearchParams(next)
  }
  const correctionId = searchParams.get('correct')
  const source = tasks.find(task => task.id === correctionId)
  const canCorrect = source && ['under_review', 'failed', 'cancelled', 'completed'].includes(source.status)
  const creating = searchParams.get('create') === '1'
  const activeEditor = canCorrect ? { key: `correction:${source.id}`, sourceId: source.id, projectId: undefined }
    : creating ? { key: `new:${projectFilter}`, sourceId: undefined, projectId: projectFilter || undefined } : null
  const [editor, setEditor] = useState(activeEditor)
  const [editorGeneration, setEditorGeneration] = useState(0)
  // The editor identity is view state: retain one in-memory draft when its URL closes.
  if (activeEditor && editor?.key !== activeEditor.key) setEditor(activeEditor)
  const editorSource = editor?.sourceId ? tasks.find(task => task.id === editor.sourceId) : undefined
  const [createdId, setCreatedId] = useState('')
  const [warning, setWarning] = useState('')
  const [planning, setPlanning] = useState(false)
  const [reviewing, setReviewing] = useState(false)
  const stale = Boolean(loading || !system || error || resyncRequired || connection !== 'connected')
  const plan = (id: string) => { runtime.setTaskId(id); setPlanning(true) }
  const inspectFromDrawer = (id: string) => { setPlanning(false); setReviewing(false); requestAnimationFrame(() => selectTask(id)) }
  const setEditorParams = (field?: 'create' | 'correct', value?: string) => {
    const next = new URLSearchParams(searchParams)
    next.delete('create')
    next.delete('correct')
    if (field && value) next.set(field, value)
    setSearchParams(next)
  }
  const openCreation = () => { setPlanning(false); setEditorParams('create', '1'); setCreatedId('') }
  const correct = (id: string) => { setPlanning(false); setEditorParams('correct', id); setCreatedId('') }

  const roots = tasks.filter(task => !task.parentTaskId)
  const openCount = roots.filter(task => !terminalStatuses.has(task.status)).length
  const completedCount = roots.filter(task => task.status === 'completed').length
  const blockedCount = tasks.filter(task => task.blockedBy.length > 0 || task.status === 'failed').length
  const pendingApprovalCount = approvals.filter(a => a.status === 'pending').length

  return (
    <motion.div
      className="tasks-workspace"
      initial={reducedMotion ? undefined : { opacity: 0 }}
      animate={{ opacity: 1 }}
      transition={{ duration: 0.22 }}
    >
      <header className="tasks-command-bar">
        <div className="tasks-bar-left">
          <div>
            <p className="eyebrow">Execution Command Center</p>
            <h1>Tasks</h1>
          </div>
          <div className="tasks-bar-pills" aria-label="Execution posture summary">
            <span className="tasks-pill"><i aria-hidden="true" />{openCount} Open</span>
            <span className={`tasks-pill ${blockedCount > 0 ? 'is-warn' : ''}`}><i aria-hidden="true" />{blockedCount} Blocked / Failed</span>
            <span className="tasks-pill is-emerald"><i aria-hidden="true" />{completedCount} Completed</span>
            {pendingApprovalCount > 0 ? (
              <span className="tasks-pill is-violet"><i aria-hidden="true" />{pendingApprovalCount} Approvals</span>
            ) : null}
            {projectFilter ? (
              <span className="tasks-pill is-violet">
                <i aria-hidden="true" />
                Project: {filteredProjectTitle}
                <button
                  type="button"
                  aria-label="Clear project filter"
                  onClick={clearProjectFilter}
                  style={{ background: 'none', border: 0, color: 'inherit', cursor: 'pointer', padding: '0 2px', marginLeft: 4 }}
                >
                  ×
                </button>
              </span>
            ) : null}
          </div>
        </div>
        <button type="button" className="primary tasks-new-btn" onClick={openCreation}>
          <NavIcon name="plus" />New task
        </button>
      </header>

      {correctionId && !loading && !canCorrect && (
        <p className="task-index-notice" role="alert">
          {source ? 'This task is still active. Inspect its progress or cancel it before creating a correction.' : 'The source task is unavailable. Refresh the Hub and inspect task history.'}
        </p>
      )}
      {createdId && (
        <div className="task-created-banner">
          <NavIcon name="approvals" />
          <div>
            <strong role="status">Task created and queued</strong>
            <p>{tasks.find(task => task.id === createdId)?.title ?? createdId}</p>
            {warning && <p role="status">{warning}</p>}
            <small>Creating a request does not authorize execution.</small>
          </div>
          <button type="button" className="primary" onClick={() => plan(createdId)}>Open planning for this task</button>
          <button type="button" className="secondary" onClick={() => selectTask(createdId)}>Inspect task</button>
          <button type="button" className="secondary" aria-label="Dismiss creation confirmation" onClick={() => setCreatedId('')}>
            <NavIcon name="close" />
          </button>
        </div>
      )}

      <TaskIndex
        tasks={tasks}
        agents={agents}
        identities={runtime.identities}
        approvals={approvals}
        confirmed={Boolean(system)}
        stale={stale}
        loading={loading}
        onInspect={selectTask}
        onRefresh={refresh}
        onPlan={plan}
        onCorrect={correct}
        onApprovals={() => setReviewing(true)}
        onSelectAgent={selectAgent}
        initialAssignment={agentFilter}
        initialTaskId={taskParam}
        initialView={viewParam}
        projectFilter={projectFilter}
        projectTitle={filteredProjectTitle}
        onClearProject={clearProjectFilter}
      />

      <ActionDrawer open={creating || Boolean(canCorrect)} title={editor?.sourceId ? 'Correct task input' : 'New task'} onClose={() => setEditorParams()}>
        {editor && (!editor.sourceId || editorSource) && (
          <>
            <h1>{canCorrect ? 'Revise the request' : 'Start with a clear request'}</h1>
            <p className="muted">Save your desired outcome. Planning and execution require separate authorization.</p>
            {stale && <p role="status">Reconnect and refresh state before creating work.</p>}
            <fieldset disabled={stale}>
              <TaskCreateForm
                key={`${editor.key}:${editorGeneration}`}
                source={editorSource}
                projectId={editor.projectId}
                onCreated={(task, storageWarning) => {
                  setCreatedId(task.id)
                  setWarning(storageWarning)
                  setEditorGeneration(value => value + 1)
                  setEditorParams()
                }}
              />
            </fieldset>
          </>
        )}
      </ActionDrawer>
      <ActionDrawer open={planning} title="Plan this task" onClose={() => setPlanning(false)}>
        <Suspense fallback={<p role="status">Loading planning...</p>}>
          {planning && <Planning onInspectTask={inspectFromDrawer} onCreateTask={openCreation} onCorrectTask={correct} />}
        </Suspense>
      </ActionDrawer>
      <ActionDrawer open={reviewing} title="Review task approvals" onClose={() => setReviewing(false)}>
        <Suspense fallback={<p role="status">Loading approvals...</p>}>
          {reviewing && <ApprovalInbox onInspectTask={inspectFromDrawer} onOpenPlanning={() => { setReviewing(false); setPlanning(true) }} />}
        </Suspense>
      </ActionDrawer>
    </motion.div>
  )
}
