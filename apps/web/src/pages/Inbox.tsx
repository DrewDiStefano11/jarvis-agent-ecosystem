import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { AgentAvatar } from '../components/AgentAvatar'
import { PlanningOutput } from '../components/PlanningOutput'
import { useAppStore } from '../state/AppStore'
import type { ResultReviewItem, ReviewDecision } from '../types/results'
import '../styles/results.css'

function ReviewCard({ item }: { item: ResultReviewItem }) {
  const { results, system, agents, selectTask, refresh } = useAppStore()
  const [reason, setReason] = useState('')
  const [revision, setRevision] = useState('')
  const [changes, setChanges] = useState(false)
  const execution = item.execution
  const agent = agents?.find(a => a.id === execution.targetAgentId)
  const disabled = results.busy || Boolean(results.pending) || !system || system.emergencyStop
  const decide = async (decision: ReviewDecision) => {
    try { await results.decide(item, decision, reason, decision === 'request_changes' ? revision : undefined); await refresh() }
    catch { /* Shared state preserves command and acknowledgement status. */ }
  }
  return (
    <article className="result-review-card" aria-label={`Review ${item.taskTitle}`}>
      <header>
        <div style={{ display: 'flex', alignItems: 'flex-start', gap: 12 }}>
          <AgentAvatar id={execution.targetAgentId} name={agent?.name} size="md" active />
          <div>
            <span className="result-status">Awaiting your review</span>
            <h2>{item.taskTitle}</h2>
            <small className="muted" style={{ fontSize: '0.76rem' }}>
              Prepared by {agent?.name ?? execution.targetAgentId} · {execution.provider ?? 'Unknown'} / {execution.model ?? 'Unknown'}
            </small>
          </div>
        </div>
        <button className="secondary" onClick={() => selectTask(execution.taskId)}>Open task</button>
      </header>
      {execution.result && <PlanningOutput result={execution.result} compact />}
      <details className="result-provenance">
        <summary>Generation evidence &amp; provenance hash</summary>
        <dl>
          <div><dt>Provider / model</dt><dd>{execution.provider ?? 'Not recorded'} / {execution.model ?? 'Not recorded'}</dd></div>
          <div><dt>Execution</dt><dd>{execution.executionId}</dd></div>
          <div><dt>Original result SHA-256</dt><dd>{execution.resultHash}</dd></div>
          <div><dt>Runtime checkpoint</dt><dd>{item.checkpointId} · version {item.runVersion}</dd></div>
          <div><dt>Generated</dt><dd>{execution.completedAt ? new Date(execution.completedAt).toLocaleString() : 'Time not recorded'}</dd></div>
        </dl>
        <p>The original model response {execution.result?.requiresHumanReview ? 'requested' : 'did not request'} human review. Captured goal consent can also require operator review. Your decision preserves the original model evidence.</p>
      </details>
      <div className="result-decision">
        <label>
          Review note
          <textarea value={reason} maxLength={2000} onChange={event => setReason(event.target.value)} disabled={disabled} placeholder="Record what you checked and why you made this decision." />
        </label>
        {changes && (
          <label>
            Full revised request
            <textarea aria-label="Full revised request" value={revision} maxLength={2000} onChange={event => setRevision(event.target.value)} disabled={disabled} placeholder="Describe the complete revised outcome and constraints for the new draft." />
            <small>A new correction draft will be created. Planning is queued separately.</small>
          </label>
        )}
        <div className="result-actions">
          <button className="primary" disabled={disabled || reason.trim().length < 3} onClick={() => void decide('accept')}>Accept result</button>
          {changes
            ? <button className="secondary" disabled={disabled || reason.trim().length < 3 || revision.trim().length < 3} onClick={() => void decide('request_changes')}>Create correction draft</button>
            : <button className="secondary" disabled={disabled} onClick={() => setChanges(true)}>Request changes</button>}
          <button className="result-reject" disabled={disabled || reason.trim().length < 3} onClick={() => void decide('reject')}>Reject result</button>
        </div>
      </div>
    </article>
  )
}

export function Inbox() {
  const { results, system, tasks, approvals, agents, selectTask, refresh } = useAppStore()
  const { refresh: refreshResults } = results
  useEffect(() => { void refreshResults() }, [refreshResults])

  const [selectedExecId, setSelectedExecId] = useState<string>('')
  const selectedItem = results.items.find(i => i.execution.executionId === selectedExecId) ?? results.items[0] ?? null

  const completedCount = tasks.filter(t => t.status === 'completed').length
  const activeCount = tasks.filter(t => ['in_progress', 'planning', 'assigned'].includes(t.status)).length
  const pendingApprovals = approvals.filter(a => a.status === 'pending').length
  const blockersCount = tasks.filter(t => t.blockedBy.length > 0 || t.status === 'failed').length
  const totalRatio = tasks.length ? Math.round((completedCount / tasks.length) * 100) : 0

  return (
    <div className="results-workspace">
      <header className="results-heading">
        <div>
          <p className="eyebrow">Decision triage &amp; daily briefing</p>
          <h1>Inbox</h1>
          <p>Review model outputs, verify assumptions, and dispatch clear decisions from a focused workspace.</p>
        </div>
        <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
          <Link to="/tasks" className="secondary">Open Tasks →</Link>
          <button className="secondary" disabled={results.loading || results.busy} onClick={() => void refreshResults()}>
            {results.loading ? 'Refreshing…' : 'Refresh results'}
          </button>
        </div>
      </header>

      <section className="inbox-pulse-banner" aria-label="Workspace briefing">
        <div className="inbox-pulse-ring">
          <div className="inbox-donut" title={`${totalRatio}% of loaded tasks completed`}>
            <svg viewBox="0 0 48 48" aria-hidden="true">
              <circle cx="24" cy="24" r="19" fill="none" stroke="rgba(255,255,255,0.08)" strokeWidth="4.2" />
              <circle
                cx="24"
                cy="24"
                r="19"
                fill="none"
                stroke="#34d399"
                strokeWidth="4.2"
                strokeLinecap="round"
                pathLength="100"
                strokeDasharray={`${totalRatio} 100`}
                transform="rotate(-90 24 24)"
              />
            </svg>
            <strong>{totalRatio}%</strong>
          </div>
          <div>
            <span className="eyebrow">Daily Briefing</span>
            <h2 style={{ margin: '2px 0 0', fontSize: '1.02rem' }}>Operational Triage Pulse</h2>
            <small className="muted">{activeCount} active runs across loaded projects</small>
          </div>
        </div>
        <div className="inbox-pulse-metrics">
          <div className="inbox-metric-tile is-warn"><small>Pending reviews</small><strong>{results.items.length}</strong></div>
          <div className="inbox-metric-tile"><small>Action approvals</small><strong>{pendingApprovals}</strong></div>
          <div className="inbox-metric-tile is-bad"><small>Blockers / failures</small><strong>{blockersCount}</strong></div>
          <div className="inbox-metric-tile is-ok"><small>Completed work</small><strong>{completedCount}</strong></div>
        </div>
      </section>

      {results.error && <p className="result-error" role="alert">{results.error}</p>}
      {!results.actorId && !results.loading && (
        <section className="reviewer-setup">
          <h2>Enable local result review</h2>
          <p>Create a dedicated local reviewer with permission to read and decide saved results. This grants no model, workspace or execution permission.</p>
          <button className="primary" disabled={results.busy} onClick={() => void results.setup()}>Enable local result review</button>
        </section>
      )}
      {system?.emergencyStop && <p className="result-error" role="status">Emergency stop is active. Review decisions are blocked.</p>}
      {results.pending && (
        <section className="result-pending" role="status">
          <h2>Decision acknowledgement pending</h2>
          <p>Your captured {results.pending.decision.replaceAll('_', ' ')} decision for {results.pending.execution_id} is retained. Retry sends the exact same command.</p>
          <button disabled={results.busy || Boolean(system?.emergencyStop)} onClick={async () => { try { await results.retry(); await refresh() } catch { /* Error remains visible. */ } }}>
            Retry captured decision
          </button>
        </section>
      )}
      {results.receipt && (
        <section className="result-receipt" role="status">
          <h2>{results.receipt.decision === 'accept' ? 'Result accepted' : results.receipt.decision === 'request_changes' ? 'Correction draft created' : 'Result rejected'}</h2>
          <p>Decision saved {new Date(results.receipt.reviewedAt).toLocaleString()}.</p>
          <div>
            {results.receipt.artifactId && <Link to="/library">View accepted output in Library →</Link>}
            {results.receipt.correctionTaskId && <button className="secondary" onClick={() => selectTask(results.receipt!.correctionTaskId!)}>Open correction draft</button>}
          </div>
        </section>
      )}
      {results.actorId && !results.loading && !results.items.length && !results.error && (
        <section className="results-empty">
          <h2>You’re up to date</h2>
          <p>No saved planning results are currently awaiting your review.</p>
          <Link to="/work">View work →</Link>
        </section>
      )}

      {selectedItem && (
        <div className="triage-split">
          <aside className="triage-queue" aria-label="Review queue">
            <div className="triage-queue-head">
              <span>Queue</span>
              <span>{results.items.length} awaiting decision</span>
            </div>
            {results.items.map(item => {
              const agent = agents?.find(a => a.id === item.execution.targetAgentId)
              const active = item.execution.executionId === selectedItem.execution.executionId
              return (
                <button
                  key={item.execution.executionId}
                  type="button"
                  className="triage-queue-btn"
                  aria-current={active ? 'true' : undefined}
                  onClick={() => setSelectedExecId(item.execution.executionId)}
                >
                  <div className="triage-queue-top">
                    <AgentAvatar id={item.execution.targetAgentId} name={agent?.name} size="sm" active={active} />
                    <strong>{item.taskTitle}</strong>
                  </div>
                  <div className="triage-queue-meta">
                    <span>{agent?.name ?? item.execution.targetAgentId} · {item.execution.provider ?? 'model'}</span>
                    <span>{item.execution.completedAt ? new Date(item.execution.completedAt).toLocaleDateString() : '—'}</span>
                  </div>
                </button>
              )
            })}
          </aside>
          <div className="result-review-list">
            <ReviewCard key={selectedItem.execution.executionId} item={selectedItem} />
          </div>
        </div>
      )}

      <footer className="results-footer">
        <span>Action authorization has its own review flow.</span>
        <Link to="/approvals">Open action approval records →</Link>
      </footer>
    </div>
  )
}
