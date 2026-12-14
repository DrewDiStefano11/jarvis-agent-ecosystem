import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { PlanningOutput } from '../components/PlanningOutput'
import { SelectMenu } from '../components/SelectMenu'
import { useAppStore } from '../state/AppStore'
import '../styles/results.css'

const sortLibraryOptions = [
  { value: 'newest', label: 'Recently accepted', icon: 'planning' },
  { value: 'title', label: 'Name A–Z', icon: 'file' },
]

export function Library() {
  const { results, selectTask, tasks } = useAppStore()
  const { refresh } = results
  useEffect(() => { void refresh() }, [refresh])
  const [query, setQuery] = useState('')
  const [order, setOrder] = useState('newest')
  const byTask = new Map(tasks.map(task => [task.id, task]))
  const filtered = results.artifacts.filter(item => [
    item.name, item.summary, item.resultHash, item.taskId, item.review.id,
    byTask.get(item.taskId)?.projectId, byTask.get(item.taskId)?.title,
  ].join(' ').toLowerCase().includes(query.trim().toLowerCase()))
  filtered.sort((a,b) => order === 'title' ? a.name.localeCompare(b.name)
    : Date.parse(b.review.reviewedAt) - Date.parse(a.review.reviewedAt))
  return <div className="results-workspace"><header className="results-heading"><div><p className="eyebrow">Saved outcomes</p><h1>Library</h1><p>Accepted planning outputs with their original content and review evidence.</p></div><button className="secondary" disabled={results.loading} onClick={() => void refresh()}>{results.loading ? 'Refreshing…' : 'Refresh Library'}</button></header>
    {results.error && <p className="result-error" role="alert">{results.error}</p>}
    {!results.actorId && !results.loading && <section className="reviewer-setup"><h2>Local reviewer setup required</h2><p>Enable local result review to read accepted task outputs.</p><Link to="/inbox">Open Inbox →</Link></section>}
    {results.actorId && !results.loading && !results.artifacts.length && !results.error && <section className="results-empty"><h2>Your accepted outputs will appear here</h2><p>Review a saved planning result in Inbox to add its original JSON output.</p><Link to="/inbox">Open Inbox →</Link></section>}
    {results.artifacts.length > 0 && <div className="library-filters">
      <input type="search" aria-label="Search accepted outputs" placeholder="Search by project, task, content summary or hash…" value={query} onChange={e => setQuery(e.target.value)}/>
      <SelectMenu ariaLabel="Sort outputs" value={order} options={sortLibraryOptions} onChange={setOrder} />
      <span role="status">{filtered.length} of {results.artifacts.length} outputs</span>
    </div>}
    <div className="result-review-list">{filtered.map(artifact => <article className="result-review-card" key={artifact.id}><header><div><span className="result-status accepted">Accepted output</span><h2>{artifact.name}</h2><p>{artifact.summary}</p></div></header><dl className="library-evidence"><div><dt>Accepted</dt><dd>{new Date(artifact.review.reviewedAt).toLocaleString()}</dd></div><div><dt>Original SHA-256</dt><dd>{artifact.resultHash}</dd></div><div><dt>Review</dt><dd>{artifact.review.id}</dd></div></dl><div className="result-actions"><button className="secondary" onClick={() => void results.preview(artifact)}>Preview output</button><button className="primary" onClick={() => void results.download(artifact)}>Download JSON</button><button className="secondary" onClick={() => selectTask(artifact.taskId)}>Open source task</button></div>{results.previews[artifact.id] && <PlanningOutput result={results.previews[artifact.id]!}/>}</article>)}</div>
  </div>
}
