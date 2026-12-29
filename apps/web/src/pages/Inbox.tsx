import { useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { ShieldAlert } from 'lucide-react'
import { AgentAvatar } from '../components/AgentAvatar'
import { PlanningOutput } from '../components/PlanningOutput'
import { InboxActivity } from '../components/InboxActivity'
import { InboxBriefing } from '../components/InboxBriefing'
import { InboxReminders } from '../components/InboxReminders'
import { useLocalPrefs } from '../state/preferences'
import { useAppStore } from '../state/AppStore'
import { projectTitle } from '../state/projectVisual'
import type { ResultReviewItem, ReviewDecision } from '../types/results'
import '../styles/results.css'

function ReviewCard({ item, compact }: { item: ResultReviewItem; compact: boolean }) {
  const { results, system, agents, tasks = [], selectTask, selectAgent, refresh } = useAppStore()
  const [reason, setReason] = useState('')
  const [revision, setRevision] = useState('')
  const [developmentRequest, setDevelopmentRequest] = useState('')
  const [draftDevelopment, setDraftDevelopment] = useState(false)
  const [changes, setChanges] = useState(false)
  const execution = item.execution
  const agent = agents?.find(a => a.id === execution.targetAgentId)
  const linkedTask = tasks.find(t => t.id === execution.taskId)
  const canOpenAgent = typeof selectAgent === 'function'
  const disabled = results.busy || results.awaitingReviewer || Boolean(results.pending) || !system || system.emergencyStop

  const decide = async (decision: ReviewDecision, development?: string) => {
    try {
      await results.decide(
        item, decision, reason, decision === 'request_changes' ? revision : undefined, development,
      )
      await refresh()
    } catch {
      /* Shared state preserves command and acknowledgement status. */
    }
  }

  return (
    <article className="result-review-card inbox-review-shell" aria-label={`Review ${item.taskTitle}`}>
      <header className="inbox-review-header">
        <div style={{ display: 'flex', alignItems: 'flex-start', gap: 12, minWidth: 0 }}>
          {canOpenAgent ? (
            <button
              type="button"
              onClick={() => selectAgent(execution.targetAgentId)}
              title={`Inspect agent ${agent?.name ?? execution.targetAgentId}`}
              style={{ background: 'none', border: 0, padding: 0, cursor: 'pointer', flexShrink: 0 }}
            >
              <AgentAvatar id={execution.targetAgentId} name={agent?.name} size="md" active />
            </button>
          ) : (
            <AgentAvatar id={execution.targetAgentId} name={agent?.name} size="md" active />
          )}
          <div style={{ minWidth: 0 }}>
            <span className="result-status">Awaiting your review</span>
            <h2>{item.taskTitle}</h2>
            <small className="muted" style={{ fontSize: '0.75rem' }}>
              Prepared by{' '}
              {canOpenAgent ? (
                <button
                  type="button"
                  className="link-button"
                  style={{ fontSize: 'inherit', padding: 0 }}
                  onClick={() => selectAgent(execution.targetAgentId)}
                >
                  {agent?.name ?? execution.targetAgentId}
                </button>
              ) : (
                agent?.name ?? execution.targetAgentId
              )}{' '}
              · {execution.provider ?? 'Unknown'} / {execution.model ?? 'Unknown'}
              {linkedTask?.projectId ? (
                <>
                  {' '}·{' '}
                  <Link to={`/projects?id=${encodeURIComponent(linkedTask.projectId)}`}>
                    {projectTitle(linkedTask.projectId)}
                  </Link>
                </>
              ) : null}
            </small>
          </div>
        </div>
        <button className="secondary" type="button" onClick={() => selectTask(execution.taskId)}>
          Open task
        </button>
      </header>

      <div className="inbox-review-scroll">
        {linkedTask?.request && <section className="task-original-request">
          <h3>Original request</h3>
          <p>{linkedTask.request}</p>
        </section>}
        {execution.result && <PlanningOutput result={execution.result} compact={compact} />}
        <details className="result-provenance">
          <summary>Generation evidence &amp; provenance hash</summary>
          <dl>
            <div><dt>Provider / model</dt><dd>{execution.provider ?? 'Not recorded'} / {execution.model ?? 'Not recorded'}</dd></div>
            <div><dt>Execution</dt><dd>{execution.executionId}</dd></div>
            <div><dt>Original result SHA-256</dt><dd>{execution.resultHash}</dd></div>
            <div><dt>Runtime checkpoint</dt><dd>{item.checkpointId} · version {item.runVersion}</dd></div>
            <div><dt>Generated</dt><dd>{execution.completedAt ? new Date(execution.completedAt).toLocaleString() : 'Time not recorded'}</dd></div>
          </dl>
          <p>
            The original model response {execution.result?.requiresHumanReview ? 'requested' : 'did not request'} human review.
            Captured goal consent can also require operator review. Your decision preserves the original model evidence.
          </p>
        </details>
      </div>

      <div className="inbox-decision-dock">
        {changes && (
          <label className="inbox-revision-label">
            Full revised request
            <textarea
              aria-label="Full revised request"
              value={revision}
              maxLength={2000}
              onChange={event => setRevision(event.target.value)}
              disabled={disabled}
              placeholder="Describe the complete revised outcome and constraints for the new draft."
            />
            <small className="muted" style={{ fontWeight: 400 }}>
              A new correction draft will be created. Planning is queued separately.
            </small>
          </label>
        )}

        {item.canDraftDevelopment && draftDevelopment && (
          <label className="inbox-note-label">
            Development request
            <textarea
              value={developmentRequest}
              maxLength={2000}
              onChange={event => setDevelopmentRequest(event.target.value)}
              disabled={disabled}
              placeholder="Describe the authorized development objective for the draft."
            />
          </label>
        )}
        <div className="inbox-decision-row">
          <label className="inbox-note-label">
            Review note
            <textarea
              value={reason}
              maxLength={2000}
              onChange={event => setReason(event.target.value)}
              disabled={disabled}
              placeholder="Record verification note and decision rationale"
            />
          </label>
          <div className="inbox-btn-group">
            <button className="primary" disabled={disabled || reason.trim().length < 3} onClick={() => void decide('accept')}>
              Accept result
            </button>
            {item.canDraftDevelopment && (
              draftDevelopment ? (
                <button
                  className="secondary"
                  disabled={disabled || reason.trim().length < 3 || developmentRequest.trim().length < 3}
                  onClick={() => void decide('accept', developmentRequest)}
                >
                  Accept and create development draft
                </button>
              ) : (
                <button className="secondary" disabled={disabled} onClick={() => setDraftDevelopment(true)}>
                  Draft development work
                </button>
              )
            )}
            {changes ? (
              <button
                className="secondary"
                disabled={disabled || reason.trim().length < 3 || revision.trim().length < 3}
                onClick={() => void decide('request_changes')}
              >
                Create correction draft
              </button>
            ) : (
              <button className="secondary" disabled={disabled} onClick={() => setChanges(true)}>
                Request changes
              </button>
            )}
            <button className="result-reject" disabled={disabled || reason.trim().length < 3} onClick={() => void decide('reject')}>
              Reject result
            </button>
          </div>
        </div>
      </div>
    </article>
  )
}

export function Inbox() {
  const { prefs } = useLocalPrefs()
  const [searchParams, setSearchParams] = useSearchParams()
  const { results, system, tasks, approvals, agents, reminders, selectTask, refresh } = useAppStore()
  const view = searchParams.get('view')
  const reloadReminders = reminders?.reload
  useEffect(() => {
    if (!reloadReminders) return
    void reloadReminders()
    const interval = window.setInterval(() => { if (!document.hidden) void reloadReminders() }, 30_000)
    const onFocus = () => void reloadReminders()
    window.addEventListener('focus', onFocus)
    return () => {
      window.clearInterval(interval)
      window.removeEventListener('focus', onFocus)
    }
  }, [reloadReminders])
  const overdueCount = reminders?.data?.items.filter(item => item.state === 'active' &&
    Date.parse(item.snoozedUntil ?? item.dueAt) <= Date.parse(reminders.data!.asOf)).length
  const { refresh: refreshResults } = results
  useEffect(() => { void refreshResults() }, [refreshResults])

  const linkedExecId = searchParams.get('exec')
  const [selectedExecId, setSelectedExecId] = useState('')
  const available = Boolean(results.loaded && results.actorId && !results.loading)
  const count = available ? results.items.length : results.loading ? 'Loading' : 'Unavailable'
  const selectedItem = available ? linkedExecId
    ? results.items.find(item => item.execution.executionId === linkedExecId)
    : results.items.find(item => item.execution.executionId === selectedExecId) ?? results.items[0] : undefined
  const chooseReview = (id: string) => {
    setSelectedExecId(id)
    const clearLink = linkedExecId !== null && linkedExecId !== id
    if (view || clearLink) {
      const next = new URLSearchParams(searchParams)
      next.delete('view')
      if (clearLink) next.delete('exec')
      setSearchParams(next)
    }
  }

  const completedCount = tasks.filter(t => t.status === 'completed').length
  const activeCount = tasks.filter(t => ['in_progress', 'planning', 'assigned'].includes(t.status)).length
  const pendingApprovals = approvals.filter(a => a.status === 'pending').length
  const blockersCount = tasks.filter(t => t.blockedBy.length > 0 || t.status === 'failed').length
  const totalRatio = tasks.length ? Math.round((completedCount / tasks.length) * 100) : 0

  return (
    <div className="inbox-workspace">
      <header className="inbox-command-bar">
        <div className="inbox-bar-left">
          <div>
            <p className="eyebrow">Decision triage &amp; daily briefing</p>
            <h1>Inbox</h1>
          </div>
          <span className="inbox-pulse-pill">
            <i aria-hidden="true" />
            {available ? `${count} Pending Reviews` : `Pending Reviews · ${count}`} · {pendingApprovals} Action Approvals · {totalRatio}% Done
          </span>
        </div>

        <div className="inbox-bar-actions">
          <Link to="/tasks">Open Tasks →</Link>
          <Link to="/approvals">Open Approvals →</Link>
          <button type="button" disabled={results.loading || results.busy} onClick={() => void refreshResults()}>
            {results.loading ? 'Refreshing…' : 'Refresh results'}
          </button>
        </div>
      </header>

      <nav className="inbox-productivity-actions" aria-label="Inbox views">
        <Link to="/inbox" aria-current={!view ? 'page' : undefined}>Reviews</Link>
        <Link to="/inbox?view=reminders" aria-current={view === 'reminders' ? 'page' : undefined}>Reminders{overdueCount ? ` (${overdueCount} due)` : ''}</Link>
        <Link to="/inbox?view=briefing" aria-current={view === 'briefing' ? 'page' : undefined}>Briefing</Link>
        <Link to="/inbox?view=activity" aria-current={view === 'activity' ? 'page' : undefined}>Activity</Link>
      </nav>

      <div className="inbox-workspace-grid" data-productivity={view || undefined}>
        {/* Left Briefing & Triage Queue Rail */}
        <aside className="inbox-left-rail" aria-label="Briefing pulse and triage queue">
          <section className="inbox-briefing-card" aria-label="Workspace briefing">
            <div className="inbox-briefing-top">
              <div className="inbox-donut" style={{ width: 46, height: 46 }} title={`${totalRatio}% of loaded tasks completed`}>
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
                <strong style={{ fontSize: '0.72rem' }}>{totalRatio}%</strong>
              </div>
              <div style={{ minWidth: 0 }}>
                <span className="eyebrow" style={{ margin: 0 }}>Daily Briefing</span>
                <h2 style={{ margin: '2px 0 0', fontSize: '0.94rem' }}>Operational Triage Pulse</h2>
                <small className="muted" style={{ fontSize: '0.72rem' }}>{activeCount} active tasks in the loaded snapshot</small>
              </div>
            </div>
            <div className="inbox-briefing-stats">
              <div className="inbox-stat-chip is-warn"><small>Pending reviews</small><strong>{count}</strong></div>
              <div className="inbox-stat-chip"><small>Action approvals</small><strong>{pendingApprovals}</strong></div>
              <div className="inbox-stat-chip is-bad"><small>Blockers / failures</small><strong>{blockersCount}</strong></div>
              <div className="inbox-stat-chip is-ok"><small>Completed work</small><strong>{completedCount}</strong></div>
            </div>
          </section>

          <section className="inbox-queue-box" aria-label="Review queue">
            <div className="triage-queue-head">
              <span>Queue</span>
              {available && <span>{count} awaiting decision</span>}
            </div>
            <div className="inbox-queue-scroll">
              {!available ? (
                <p className="muted">{results.loading ? 'Loading review queue…' : 'Review queue unavailable.'}</p>
              ) : results.items.length === 0 ? (
                <p className="muted" style={{ fontSize: '0.76rem', margin: '8px 2px' }}>
                  No saved planning results awaiting decision.
                </p>
              ) : (
                results.items.map(item => {
                  const agent = agents?.find(a => a.id === item.execution.targetAgentId)
                  const active = item.execution.executionId === selectedItem?.execution.executionId
                  return (
                    <button
                      key={item.execution.executionId}
                      type="button"
                      className="triage-queue-btn"
                      aria-current={active ? 'true' : undefined}
                      onClick={() => chooseReview(item.execution.executionId)}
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
                })
              )}
            </div>
          </section>

          <div className="inbox-approvals-card">
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, color: 'var(--text-secondary)' }}>
              <ShieldAlert size={14} color="#fbbf24" />
              <span>Action authorization queue ({pendingApprovals})</span>
            </span>
            <Link to="/approvals">Open action approval records →</Link>
          </div>
        </aside>

        {/* Right Review & Sticky Decision Studio */}
        <div className="inbox-detail-stage">
          {system?.emergencyStop && <p className="result-error" role="status" style={{ margin: 0 }}>Emergency stop is active. Review decisions are blocked.</p>}
          {view === 'reminders' ? <div className="inbox-productivity-scroll"><InboxReminders /></div>
            : view === 'briefing' ? <div className="inbox-productivity-scroll"><InboxBriefing /></div>
              : view === 'activity' ? <div className="inbox-productivity-scroll"><InboxActivity /></div>
                : <>
          {results.error && <p className="result-error" role="alert" style={{ margin: 0 }}>{results.error}</p>}
          {results.operatorMissing && !results.loading && (
            <section className="reviewer-setup">
              <h2>Enable local result review</h2>
              <p>Create a dedicated local reviewer with permission to read and decide saved results. This grants no model, workspace or execution permission.</p>
              <button className="primary" disabled={results.busy} onClick={() => void results.setup()}>Enable local result review</button>
            </section>
          )}
          {results.awaitingReviewer && !results.loading && (
            <p role="status">A decision is awaiting confirmation. Refresh results with the original reviewer to retry it.</p>
          )}
          {results.pending && (
            <section className="result-pending" role="status">
              <h2>Decision acknowledgement pending</h2>
              <p>Your captured {results.pending.decision.replaceAll('_', ' ')} decision for {results.pending.execution_id} is retained. Retry sends the exact same command.</p>
              <button disabled={!available || results.busy || !system || system.emergencyStop} onClick={async () => { try { await results.retry(); await refresh() } catch { /* Error remains visible. */ } }}>
                Retry captured decision
              </button>
            </section>
          )}
          {results.receipt && (
            <section className="result-receipt" role="status">
              <h2>{results.receipt.decision === 'accept' ? 'Result accepted' : results.receipt.decision === 'request_changes' ? 'Correction draft created' : 'Result rejected'}</h2>
              <p>Decision saved {new Date(results.receipt.reviewedAt).toLocaleString()}.</p>
              <div>
                {results.receipt.artifactId && (
                  <Link to={`/library?artifact=${encodeURIComponent(results.receipt.artifactId)}`}>
                    View accepted output in Library →
                  </Link>
                )}
                {results.receipt.correctionTaskId && <button className="secondary" onClick={() => selectTask(results.receipt!.correctionTaskId!)}>Open correction draft</button>}
                {results.receipt.developmentTaskId && <button className="secondary" onClick={() => selectTask(results.receipt!.developmentTaskId!)}>Open development draft</button>}
              </div>
            </section>
          )}
          {available && linkedExecId && !selectedItem && !results.error && (
            <p role="status">The linked result is no longer in the loaded review queue.</p>
          )}
          {available && !linkedExecId && !results.items.length && !results.error && (
            <section className="results-empty">
              <h2>You’re up to date</h2>
              <p>No saved planning results are currently awaiting your review.</p>
              <Link to="/work">View work →</Link>
            </section>
          )}

          {selectedItem && <ReviewCard key={selectedItem.execution.executionId} item={selectedItem} compact={prefs.briefingCompact} />}
                </>}
        </div>
      </div>
    </div>
  )
}
