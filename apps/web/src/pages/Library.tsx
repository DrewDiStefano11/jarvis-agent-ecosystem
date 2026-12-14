import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { AgentAvatar } from '../components/AgentAvatar'
import { PlanningOutput } from '../components/PlanningOutput'
import { SelectMenu } from '../components/SelectMenu'
import { useAppStore } from '../state/AppStore'
import '../styles/results.css'

const sortLibraryOptions = [
  { value: 'newest', label: 'Recently accepted', icon: 'planning' },
  { value: 'title', label: 'Name A–Z', icon: 'file' },
]

export function Library() {
  const { results, selectTask, tasks, agents } = useAppStore()
  const { refresh } = results
  useEffect(() => { void refresh() }, [refresh])
  const [query, setQuery] = useState('')
  const [order, setOrder] = useState('newest')
  const [activeArtifactId, setActiveArtifactId] = useState<string>('')
  const byTask = new Map(tasks.map(task => [task.id, task]))
  const filtered = results.artifacts.filter(item => [
    item.name, item.summary, item.resultHash, item.taskId, item.review.id,
    byTask.get(item.taskId)?.projectId, byTask.get(item.taskId)?.title,
  ].join(' ').toLowerCase().includes(query.trim().toLowerCase()))
  filtered.sort((a, b) => order === 'title' ? a.name.localeCompare(b.name)
    : Date.parse(b.review.reviewedAt) - Date.parse(a.review.reviewedAt))

  const inspectedArtifact = filtered.find(a => a.id === activeArtifactId) ?? filtered[0] ?? null
  const inspectedPreview = inspectedArtifact ? results.previews[inspectedArtifact.id] : null
  const jsonCount = results.artifacts.filter(a => a.name.endsWith('.json')).length
  const mdCount = results.artifacts.length - jsonCount

  return (
    <div className="results-workspace">
      <header className="results-heading">
        <div>
          <p className="eyebrow">Verified outcomes &amp; knowledge gallery</p>
          <h1>Library</h1>
          <p>Accepted planning outputs paired with SHA-256 verification and source provenance.</p>
        </div>
        <button className="secondary" disabled={results.loading} onClick={() => void refresh()}>
          {results.loading ? 'Refreshing…' : 'Refresh Library'}
        </button>
      </header>

      {results.artifacts.length > 0 && (
        <section className="inbox-pulse-banner" aria-label="Library overview" style={{ padding: '12px 18px' }}>
          <div className="inbox-pulse-metrics">
            <div className="inbox-metric-tile is-ok"><small>Accepted Outputs</small><strong>{results.artifacts.length}</strong></div>
            <div className="inbox-metric-tile"><small>Markdown Specs</small><strong>{mdCount}</strong></div>
            <div className="inbox-metric-tile"><small>Structured JSON</small><strong>{jsonCount}</strong></div>
            <div className="inbox-metric-tile"><small>Integrity Status</small><strong style={{ fontSize: '1rem', color: 'var(--accent)' }}>SHA-256 Checked</strong></div>
          </div>
        </section>
      )}

      {results.error && <p className="result-error" role="alert">{results.error}</p>}
      {!results.actorId && !results.loading && (
        <section className="reviewer-setup">
          <h2>Local reviewer setup required</h2>
          <p>Enable local result review to read accepted task outputs.</p>
          <Link to="/inbox">Open Inbox →</Link>
        </section>
      )}
      {results.actorId && !results.loading && !results.artifacts.length && !results.error && (
        <section className="results-empty">
          <h2>Your accepted outputs will appear here</h2>
          <p>Review a saved planning result in Inbox to add its original JSON output.</p>
          <Link to="/inbox">Open Inbox →</Link>
        </section>
      )}
      {results.artifacts.length > 0 && (
        <div className="library-filters">
          <input
            type="search"
            aria-label="Search accepted outputs"
            placeholder="Search by project, task, content summary or hash…"
            value={query}
            onChange={e => setQuery(e.target.value)}
          />
          <SelectMenu ariaLabel="Sort outputs" value={order} options={sortLibraryOptions} onChange={setOrder} />
          <span role="status" className="muted" style={{ fontSize: '0.8rem' }}>{filtered.length} of {results.artifacts.length} outputs</span>
        </div>
      )}

      <div className="library-split">
        <div className="result-review-list">
          {filtered.map(artifact => {
            const sourceTask = byTask.get(artifact.taskId)
            const leadId = sourceTask?.assignedAgentIds[0] ?? ''
            const lead = agents?.find(a => a.id === leadId)
            const ext = artifact.name.split('.').pop()?.toUpperCase() ?? 'DOC'
            return (
              <article className="result-review-card" key={artifact.id}>
                <header>
                  <div className="library-artifact-head">
                    <span className="library-file-badge" aria-hidden="true">{ext}</span>
                    <div>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                        <span className="result-status accepted">Accepted output</span>
                        {sourceTask?.projectId && <span className="status">{sourceTask.projectId}</span>}
                      </div>
                      <h2>{artifact.name}</h2>
                      <p className="muted" style={{ margin: 0, fontSize: '0.84rem' }}>{artifact.summary}</p>
                    </div>
                  </div>
                  {leadId && (
                    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: '0.76rem', color: 'var(--muted)' }}>
                      <AgentAvatar id={leadId} name={lead?.name} size="xs" />
                      {lead?.name ?? leadId}
                    </span>
                  )}
                </header>

                <details className="result-provenance" style={{ margin: '12px 0' }}>
                  <summary>Verification hash &amp; review receipt</summary>
                  <dl className="library-evidence">
                    <div><dt>Accepted</dt><dd>{new Date(artifact.review.reviewedAt).toLocaleString()}</dd></div>
                    <div><dt>Original SHA-256</dt><dd>{artifact.resultHash}</dd></div>
                    <div><dt>Review</dt><dd>{artifact.review.id}</dd></div>
                  </dl>
                </details>

                <div className="result-actions">
                  <button
                    className="secondary"
                    onClick={() => {
                      setActiveArtifactId(artifact.id)
                      void results.preview(artifact)
                    }}
                  >
                    Preview output
                  </button>
                  <button className="primary" onClick={() => void results.download(artifact)}>Download JSON</button>
                  <button className="secondary" onClick={() => selectTask(artifact.taskId)}>Open source task</button>
                </div>
              </article>
            )
          })}
        </div>

        {filtered.length > 0 && inspectedArtifact && (
          <aside className="library-preview-dock" aria-label="Artifact preview">
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10, borderBottom: '1px solid var(--line)', paddingBottom: 10 }}>
              <div>
                <span className="eyebrow">Inspector</span>
                <h3 style={{ margin: '2px 0 0', fontSize: '0.96rem' }}>{inspectedArtifact.name}</h3>
              </div>
              <button type="button" className="secondary" onClick={() => void results.preview(inspectedArtifact)}>
                {inspectedPreview ? 'Reload' : 'Load preview'}
              </button>
            </div>
            {inspectedPreview
              ? <PlanningOutput result={inspectedPreview} compact />
              : (
                <div style={{ padding: '18px 4px', textAlign: 'center' }}>
                  <p className="muted" style={{ fontSize: '0.84rem', margin: '0 0 12px' }}>
                    Click &ldquo;Preview output&rdquo; on any artifact card to verify its SHA-256 digest and render the full structured deliverable here.
                  </p>
                  <button type="button" className="primary" onClick={() => void results.preview(inspectedArtifact)}>
                    Verify &amp; Preview {inspectedArtifact.name}
                  </button>
                </div>
              )}
          </aside>
        )}
      </div>
    </div>
  )
}
