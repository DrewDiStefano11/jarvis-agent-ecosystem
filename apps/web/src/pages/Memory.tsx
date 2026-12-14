import { Link } from 'react-router-dom'
import { useAppStore } from '../state/AppStore'

export function Memory() {
  const { tasks, agents, artifacts } = useAppStore()
  const projectCount = new Set(tasks.map(task => task.projectId).filter(Boolean)).size
  return (
    <section className="memory-workspace">
      <header className="page-title">
        <div>
          <p className="eyebrow">Knowledge graph</p>
          <h1>Memory</h1>
          <p>Explore live workspace provenance across projects, tasks, agents, and artifacts.</p>
        </div>
        <Link className="secondary" to="/library">Open Library</Link>
      </header>
      <div className="panel">
        <p className="muted">
          Connected native records: {projectCount} projects, {tasks.length} tasks, {agents.length} agents, {artifacts.length} artifacts.
        </p>
      </div>
    </section>
  )
}
