import { useEffect, useRef, useState } from 'react'
import { motion, useReducedMotion } from 'motion/react'
import { Link, useSearchParams } from 'react-router-dom'
import { AgentAvatar } from '../components/AgentAvatar'
import { PlanningOutput } from '../components/PlanningOutput'
import { SelectMenu } from '../components/SelectMenu'
import { useLocalPrefs } from '../state/preferences'
import { useAppStore } from '../state/AppStore'
import { projectTitle } from '../state/projectVisual'
import '../styles/results.css'

const sortLibraryOptions = [
  { value: 'newest', label: 'Recently accepted', icon: 'planning' },
  { value: 'title', label: 'Name A–Z', icon: 'file' },
]

type FormatFilter = 'all' | 'md' | 'json'
type InspectorTab = 'rendered' | 'provenance'

function formatTimestamp(iso: string) {
  const parsed = Date.parse(iso)
  if (Number.isNaN(parsed)) return iso
  return new Date(parsed).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })
}

export function Library() {
  const { prefs } = useLocalPrefs()
  const reducedMotion = useReducedMotion()
  const [searchParams, setSearchParams] = useSearchParams()
  const { results, selectTask, selectAgent, tasks, agents } = useAppStore()
  const { preview, refresh } = results
  useEffect(() => { void refresh() }, [refresh])
  const requestedPreviewsRef = useRef<Set<string>>(new Set())
  // The guarded preview callback belongs to one reviewer discovery.
  // An ignored callback from the old scope cannot consume the new read.
  useEffect(() => { requestedPreviewsRef.current.clear() }, [preview])

  const [query, setQuery] = useState('')
  const [order, setOrder] = useState('newest')
  const [formatFilter, setFormatFilter] = useState<FormatFilter>('all')
  const [inspectorTab, setInspectorTab] = useState<InspectorTab>('rendered')
  const linkedArtifactId = searchParams.get('artifact')
  const [activeArtifactId, setActiveArtifactId] = useState('')
  const [copiedHash, setCopiedHash] = useState(false)
  const canOpenAgent = typeof selectAgent === 'function'

  const byTask = new Map(tasks.map(task => [task.id, task]))
  const available = Boolean(results.loaded && results.actorId && !results.loading)
  const jsonCount = results.artifacts.filter(a => a.name.toLowerCase().endsWith('.json')).length
  const mdCount = results.artifacts.length - jsonCount

  const filtered = (available ? results.artifacts : [])
    .filter(item => {
      const isJson = item.name.toLowerCase().endsWith('.json')
      if (formatFilter === 'json' && !isJson) return false
      if (formatFilter === 'md' && isJson) return false
      const q = query.trim().toLowerCase()
      if (!q) return true
      return [
        item.name, item.summary, item.resultHash, item.taskId, item.review.id,
        byTask.get(item.taskId)?.projectId, byTask.get(item.taskId)?.title,
      ].join(' ').toLowerCase().includes(q)
    })
    .sort((a, b) => (order === 'title'
      ? a.name.localeCompare(b.name)
      : Date.parse(b.review.reviewedAt) - Date.parse(a.review.reviewedAt)))

  const inspectedArtifact = !available ? undefined : linkedArtifactId
    ? results.artifacts.find(artifact => artifact.id === linkedArtifactId)
    : filtered.find(artifact => artifact.id === activeArtifactId) ?? filtered[0]
  const chooseArtifact = (id: string) => {
    setActiveArtifactId(id)
    if (linkedArtifactId && linkedArtifactId !== id) {
      const next = new URLSearchParams(searchParams)
      next.delete('artifact')
      setSearchParams(next)
    }
  }
  const inspectedPreview = inspectedArtifact ? results.previews[inspectedArtifact.id] : null
  useEffect(() => {
    if (!inspectedArtifact || inspectedPreview || results.error) return
    if (requestedPreviewsRef.current.has(inspectedArtifact.id)) return
    requestedPreviewsRef.current.add(inspectedArtifact.id)
    void preview(inspectedArtifact)
  }, [inspectedArtifact, inspectedPreview, preview, results.error])
  const inspectedTask = inspectedArtifact ? byTask.get(inspectedArtifact.taskId) : undefined
  const inspectedReviewer = inspectedArtifact
    ? agents.find(a => a.id === inspectedArtifact.review.actorId || inspectedTask?.assignedAgentIds?.includes(a.id))
    : undefined

  return (
    <motion.div
      className="library-workspace"
      initial={reducedMotion ? undefined : { opacity: 0 }}
      animate={{ opacity: 1 }}
      transition={{ duration: 0.22 }}
    >
      <header className="lib-command-bar">
        <div className="lib-bar-left">
          <div>
            <p className="eyebrow">Knowledge Archive</p>
            <h1>Library</h1>
          </div>
          {available && <div className="lib-pill-strip" aria-label="Library archive summary">
            <span className="lib-summary-pill is-emerald"><i aria-hidden="true" />{results.artifacts.length} Accepted</span>
            <span className="lib-summary-pill">{mdCount} MD</span>
            <span className="lib-summary-pill">{jsonCount} JSON</span>
            <span className="lib-summary-pill">SHA-256</span>
          </div>}
        </div>

        <div className="lib-bar-controls">
          <input
            type="search"
            className="lib-search-input"
            aria-label="Search accepted outputs"
            placeholder="Search deliverable, hash, project…"
            value={query}
            onChange={event => setQuery(event.target.value)}
          />
          <SelectMenu
            ariaLabel="Sort outputs"
            value={order}
            options={sortLibraryOptions}
            onChange={setOrder}
          />
          <button type="button" className="secondary" disabled={results.loading} onClick={() => void refresh()}>
            {results.loading ? 'Refreshing…' : 'Refresh Library'}
          </button>
        </div>
      </header>

      <div className="lib-workspace-grid">
        {/* Left Artifact Shelf */}
        <section className="lib-shelf-panel" aria-label="Accepted deliverable shelf">
          <div className="lib-shelf-toolbar">
            <div className="lib-filter-tabs" role="group" aria-label="Filter artifacts by format">
              <button
                type="button"
                className={`lib-filter-tab ${formatFilter === 'all' ? 'is-active' : ''}`}
                onClick={() => setFormatFilter('all')}
              >
                All ({available ? results.artifacts.length : '–'})
              </button>
              <button
                type="button"
                className={`lib-filter-tab ${formatFilter === 'md' ? 'is-active' : ''}`}
                onClick={() => setFormatFilter('md')}
              >
                Markdown ({available ? mdCount : '–'})
              </button>
              <button
                type="button"
                className={`lib-filter-tab ${formatFilter === 'json' ? 'is-active' : ''}`}
                onClick={() => setFormatFilter('json')}
              >
                JSON ({available ? jsonCount : '–'})
              </button>
            </div>
            {available && <span className="lib-count-badge">{filtered.length} of {results.artifacts.length} outputs</span>}
            <Link to="/inbox" className="lib-inbox-shortcut">Review Inbox →</Link>
          </div>

          {results.error ? (
            <div className="error-banner" role="alert">
              <span>{results.error}</span>
            </div>
          ) : null}

          <div className="lib-shelf-scroll">
            {!available ? (
              <div className="empty-box">{results.loading ? 'Loading accepted outputs…' : 'Accepted outputs unavailable.'}</div>
            ) : filtered.length === 0 ? (
              <div className="empty-box">
                {results.artifacts.length === 0
                  ? 'No accepted deliverables recorded yet. Accept reviewed model output in Inbox to archive it here.'
                  : 'No accepted deliverables match your current filter or search query.'}
              </div>
            ) : (
              filtered.map(artifact => {
                const task = byTask.get(artifact.taskId)
                const reviewer = agents.find(a => task?.assignedAgentIds?.includes(a.id) || a.id === artifact.review.actorId)
                const isJson = artifact.name.toLowerCase().endsWith('.json')
                const isActive = inspectedArtifact?.id === artifact.id
                return (
                  <article
                    key={artifact.id}
                    className={`lib-artifact-card ${isActive ? 'is-active' : ''}`}
                    onClick={() => chooseArtifact(artifact.id)}
                  >
                    <div className="lib-card-head">
                      <span className={`lib-format-emblem ${isJson ? 'is-json' : ''}`} aria-hidden="true">
                        {isJson ? 'JSON' : 'MD'}
                      </span>
                      <div className="lib-card-title-wrap">
                        <h2>{artifact.name}</h2>
                        <div className="lib-card-sub">
                          <span className="lib-hash-tag">sha256: {artifact.resultHash.slice(0, 10)}</span>
                          <span>{formatTimestamp(artifact.review.reviewedAt)}</span>
                        </div>
                      </div>
                    </div>

                    <p className="lib-card-summary">{artifact.summary}</p>

                    <div className="lib-card-meta-row">
                      <span className="lib-reviewer-chip">
                        <AgentAvatar id={reviewer?.id ?? artifact.review.actorId} name={reviewer?.name ?? artifact.review.actorId} size="xs" />
                        <span>{reviewer?.name ?? artifact.review.actorId}</span>
                      </span>
                      {task?.projectId ? (
                        <span className="lib-project-badge">{task.projectId}</span>
                      ) : null}
                    </div>

                    <div className="lib-card-actions" onClick={e => e.stopPropagation()}>
                      <button
                        type="button"
                        className="secondary"
                        onClick={event => {
                          event.stopPropagation()
                          chooseArtifact(artifact.id)
                          void results.preview(artifact)
                        }}
                      >
                        Preview output
                      </button>
                      <button
                        type="button"
                        className="primary"
                        onClick={() => void results.download(artifact)}
                      >
                        Download JSON
                      </button>
                      <button
                        type="button"
                        className="secondary"
                        onClick={() => selectTask(artifact.taskId)}
                      >
                        Open source task
                      </button>
                    </div>
                  </article>
                )
              })
            )}
          </div>
        </section>

        {/* Right Deliverable Preview & Verification Inspector */}
        <section className="lib-inspector-panel" aria-label="Deliverable preview inspector">
          {inspectedArtifact ? (
            <>
              <div className="lib-insp-header">
                <div className="lib-insp-title-block">
                  <div className="lib-insp-title">{inspectedArtifact.name}</div>
                  <div className="lib-insp-subtitle">
                    <span>Task {inspectedArtifact.taskId}</span>
                    <span>·</span>
                    <span>Review {inspectedArtifact.review.id}</span>
                    {inspectedTask?.projectId ? (
                      <>
                        <span>·</span>
                        <Link to={`/projects?id=${encodeURIComponent(inspectedTask.projectId)}`}>
                          Project {projectTitle(inspectedTask.projectId)}
                        </Link>
                      </>
                    ) : null}
                    {inspectedReviewer ? (
                      <>
                        <span>·</span>
                        {canOpenAgent ? (
                          <button
                            type="button"
                            className="link-button"
                            style={{ fontSize: 'inherit', padding: 0 }}
                            onClick={() => selectAgent(inspectedReviewer.id)}
                          >
                            {inspectedReviewer.name}
                          </button>
                        ) : (
                          <span>{inspectedReviewer.name}</span>
                        )}
                      </>
                    ) : null}
                  </div>
                </div>

                <div className="lib-insp-header-actions">
                  <Link
                    to={`/memory?node=${encodeURIComponent(`artifact:${inspectedArtifact.id}`)}`}
                    className="secondary"
                    style={{ padding: '5px 10px', borderRadius: 8, fontSize: '0.74rem', textDecoration: 'none' }}
                  >
                    Memory →
                  </Link>
                  <div className="lib-mode-switch" role="tablist" aria-label="Deliverable inspection view">
                    <button
                      type="button"
                      role="tab"
                      aria-selected={inspectorTab === 'rendered'}
                      className={inspectorTab === 'rendered' ? 'is-active' : ''}
                      onClick={() => setInspectorTab('rendered')}
                    >
                      Rendered
                    </button>
                    <button
                      type="button"
                      role="tab"
                      aria-selected={inspectorTab === 'provenance'}
                      className={inspectorTab === 'provenance' ? 'is-active' : ''}
                      onClick={() => setInspectorTab('provenance')}
                    >
                      Provenance
                    </button>
                  </div>
                </div>
              </div>

              <div className="lib-insp-scroll">
                {inspectorTab === 'rendered' ? (
                  inspectedPreview ? (
                    <PlanningOutput result={inspectedPreview} compact={prefs.briefingCompact} />
                  ) : (
                    <div className="lib-unloaded-preview">
                      <h3>Structured Deliverable Summary</h3>
                      <p>{inspectedArtifact.summary}</p>
                      <div>
                        <button
                          type="button"
                          className="secondary"
                          onClick={() => void results.preview(inspectedArtifact)}
                        >
                          Load structured preview
                        </button>
                      </div>
                    </div>
                  )
                ) : (
                  <div className="lib-provenance-grid">
                    <div className="lib-prov-cell">
                      <small>Artifact ID</small>
                      <strong>{inspectedArtifact.id}</strong>
                    </div>
                    <div className="lib-prov-cell">
                      <small>Source Task</small>
                      <strong>{inspectedTask ? `${inspectedTask.title} (${inspectedArtifact.taskId})` : inspectedArtifact.taskId}</strong>
                    </div>
                    <div className="lib-prov-cell">
                      <small>Review Receipt ID</small>
                      <strong>{inspectedArtifact.review.id}</strong>
                    </div>
                    <div className="lib-prov-cell">
                      <small>Command ID</small>
                      <strong>{inspectedArtifact.review.commandId}</strong>
                    </div>
                    <div className="lib-prov-cell">
                      <small>Execution ID</small>
                      <strong>{inspectedArtifact.review.executionId}</strong>
                    </div>
                    <div className="lib-prov-cell">
                      <small>Reviewer / Actor</small>
                      <strong>{inspectedReviewer ? `${inspectedReviewer.name} (${inspectedArtifact.review.actorId})` : inspectedArtifact.review.actorId}</strong>
                    </div>
                    <div className="lib-prov-cell is-full">
                      <small>{inspectedPreview ? 'Verified SHA-256 Digest' : 'Recorded SHA-256 Digest'}</small>
                      <strong>{inspectedArtifact.resultHash}</strong>
                    </div>
                  </div>
                )}
              </div>

              <footer className="lib-receipt-dock">
                <div className="lib-receipt-left">
                  <span className="lib-receipt-badge">{inspectedPreview ? 'SHA-256 Verified' : 'Content unverified'}</span>
                  <div className="lib-receipt-meta">
                    <code>{inspectedArtifact.resultHash.slice(0, 24)}…</code>
                    <span>Accepted by {inspectedArtifact.review.actorId} · {formatTimestamp(inspectedArtifact.review.reviewedAt)}</span>
                  </div>
                </div>
                <div className="lib-receipt-actions">
                  <button
                    type="button"
                    className="secondary"
                    onClick={() => {
                      void navigator.clipboard?.writeText(inspectedArtifact.resultHash)
                      setCopiedHash(true)
                      window.setTimeout(() => setCopiedHash(false), 1800)
                    }}
                  >
                    {copiedHash ? 'Digest copied' : 'Copy digest'}
                  </button>
                </div>
              </footer>
            </>
          ) : (
            <div className="lib-insp-scroll">
              <div className="empty-box">
                {linkedArtifactId && available && !results.error
                  ? <p role="status">The linked deliverable is unavailable in the loaded Library.</p>
                  : 'Select an accepted deliverable from the shelf to inspect its structured output and SHA-256 verification receipt.'}
              </div>
            </div>
          )}
        </section>
      </div>
    </motion.div>
  )
}
