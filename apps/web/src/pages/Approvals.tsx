import { useEffect, useRef, useState } from 'react'
import { motion, useReducedMotion } from 'motion/react'
import { Link, useSearchParams } from 'react-router-dom'
import { ApiError } from '../api/client'
import { AgentAvatar } from '../components/AgentAvatar'
import { WorkspaceAtmosphereCanvas } from '../components/WorkspaceAtmosphereCanvas'
import { useAppStore } from '../state/AppStore'
import { projectTitle, projectVisual } from '../state/projectVisual'
import type { Approval } from '../types/contracts'
import '../styles/approvals.css'

const riskPalette: Record<Approval['riskLevel'], string> = {
  black: '#ef4444',
  red: '#f87171',
  orange: '#fb923c',
  yellow: '#fbbf24',
  green: '#34d399',
}

const riskTierLabel: Record<Approval['riskLevel'], string> = {
  black: 'Prohibited',
  red: 'Critical',
  orange: 'Elevated',
  yellow: 'Standard',
  green: 'Low',
}

export function Approvals({
  onInspectTask,
  onOpenPlanning,
  initialQuery = '',
  lockedTaskId,
}: {
  onInspectTask?: (id: string) => void
  onOpenPlanning?: () => void
  initialQuery?: string
  lockedTaskId?: string
} = {}) {
  const reducedMotion = useReducedMotion()
  const [searchParams] = useSearchParams()
  const { approvals = [], agents = [], tasks = [], results, system, connection, error, loading, resyncRequired, lastSync, action, refresh, selectTask, selectAgent } = useAppStore()
  const urlId = !onOpenPlanning && !lockedTaskId ? (searchParams.get('id') ?? '') : ''
  const urlQuery = !onOpenPlanning && !lockedTaskId ? (searchParams.get('q') ?? '') : ''
  const [query, setQuery] = useState(initialQuery || urlQuery)
  const [status, setStatus] = useState('all')
  const [risk, setRisk] = useState('all')
  const [notes, setNotes] = useState<Record<string, string>>({})
  const [message, setMessage] = useState('')
  const [decisionError, setDecisionError] = useState('')
  const [busy, setBusy] = useState<string | null>(null)
  const [selectedId, setSelectedId] = useState<string>(urlId)
  const canOpenAgent = typeof selectAgent === 'function'
  const reviewQueueCount = results?.items?.length ?? 0
  const pending = useRef(false)
  const latestSync = useRef(lastSync)
  useEffect(() => { latestSync.current = lastSync }, [lastSync])
  const [uncertain, setUncertain] = useState<{ id: string; sync: string | null } | null>(null)
  const [refreshing, setRefreshing] = useState(false)
  const [checkedAt, setCheckedAt] = useState(() => Date.now())

  useEffect(() => {
    const next = approvals
      .filter(a => a.status === 'pending')
      .map(a => Date.parse(a.expiresAt))
      .filter(time => Number.isFinite(time) && time > checkedAt)
      .sort((a, b) => a - b)[0]
    if (next === undefined) return
    const timer = window.setTimeout(() => setCheckedAt(Date.now()), Math.min(Math.max(0, next - Date.now()) + 1, 2147483647))
    return () => window.clearTimeout(timer)
  }, [approvals, checkedAt])

  const stale = Boolean(error || resyncRequired || connection !== 'connected')
  const expired = (a: Approval, now = checkedAt) => a.status === 'expired' || !Number.isFinite(Date.parse(a.expiresAt)) || Date.parse(a.expiresAt) <= now
  const unavailable = (a: Approval) =>
    Boolean(lockedTaskId && a.taskId !== lockedTaskId) ||
    loading ||
    !system ||
    stale ||
    system.emergencyStop ||
    Boolean(busy) ||
    a.status !== 'pending' ||
    expired(a) ||
    (uncertain?.id === a.id && uncertain.sync === lastSync)

  const decide = async (a: Approval, decision: 'approve' | 'reject') => {
    if (pending.current || expired(a, Date.now()) || unavailable(a) || (decision === 'approve' && a.riskLevel === 'black')) return
    if (
      decision === 'approve' &&
      a.riskLevel === 'red' &&
      !window.confirm(`Approve this red-risk demonstration decision?\n${a.title}\n${a.exactActionPreview}\nThis does not authorize native workspace execution.`)
    ) return
    pending.current = true
    setBusy(a.id)
    setMessage('')
    setDecisionError('')
    try {
      await action(`/api/approvals/${encodeURIComponent(a.id)}/${decision}`, { decisionNote: notes[a.id]?.trim() || null })
      setMessage(`Approval ${decision === 'approve' ? 'approved' : 'rejected'}. Decision request acknowledged; inspect the refreshed record.`)
    } catch (caught) {
      if (caught instanceof ApiError) setDecisionError(`${caught.message} (${caught.code}). Refresh the record before another decision.`)
      else {
        setUncertain({ id: a.id, sync: latestSync.current })
        setDecisionError('Decision outcome could not be confirmed. Refresh state before retrying; the server may have recorded it. No automatic replay was sent.')
      }
    } finally {
      pending.current = false
      setBusy(null)
    }
  }

  const scoped = approvals.filter(a => !lockedTaskId || a.taskId === lockedTaskId)
  const visible = scoped.filter(a =>
    (status === 'all' || a.status === status) &&
    (risk === 'all' || a.riskLevel === risk) &&
    [
      a.title, a.description, a.reason, a.actionType, a.id, a.taskId, a.requestedByAgentId,
      tasks.find(t => t.id === a.taskId)?.title,
      agents.find(t => t.id === a.requestedByAgentId)?.name,
    ].join(' ').toLowerCase().includes(query.trim().toLowerCase())
  )

  const standalone = !onOpenPlanning && !lockedTaskId
  const pendingCount = scoped.filter(a => a.status === 'pending').length
  const blackCount = scoped.filter(a => a.riskLevel === 'black').length
  const selectedApproval = visible.find(a => a.id === selectedId) ?? visible[0] ?? null
  const selectedAgent = selectedApproval ? agents.find(x => x.id === selectedApproval.requestedByAgentId) : undefined

  const riskCounts = (['black', 'red', 'orange', 'yellow', 'green'] as const).map(level => ({
    level,
    count: scoped.filter(a => a.riskLevel === level).length,
    color: riskPalette[level],
  }))

  const queueContent = (
    <div className="approval-record-list">
      {!visible.length && !loading && (
        <div className="ap-empty-state">
          <p>{scoped.length ? 'No approvals match these filters.' : stale || !system ? 'Approval records have not been confirmed.' : 'No demonstration approval records are available.'}</p>
        </div>
      )}
      {visible.map(a => {
        const isExpired = expired(a)
        const blocked = unavailable(a) || Boolean(busy)
        const agent = agents.find(x => x.id === a.requestedByAgentId)
        const taskTitle = tasks.find(t => t.id === a.taskId)?.title ?? a.taskId
        const isSelected = selectedApproval?.id === a.id
        return (
          <article
            className={`approval-record risk-edge-${a.riskLevel} ${isSelected ? 'is-selected' : ''}`}
            key={a.id}
            aria-label={a.title}
            onClick={() => setSelectedId(a.id)}
          >
            <header>
              <h2>{a.title}</h2>
              <div className="approval-record-state">
                <span className={`approval-risk risk-${a.riskLevel}`}>{a.riskLevel} risk</span>
                <span>{a.status}</span>
              </div>
            </header>

            <p className="approval-context">
              <AgentAvatar id={agent?.id ?? a.requestedByAgentId} name={agent?.name ?? a.requestedByAgentId} size="xs" />
              <span>{`Agent: ${agent?.name ?? a.requestedByAgentId} · Task: ${taskTitle}`}</span>
            </p>

            <div className="approval-record-layout">
              <div>
                <dl className="approval-record-details">
                  <div><dt>Description</dt><dd>{a.description}</dd></div>
                  <div><dt>Reason</dt><dd>{a.reason}</dd></div>
                  <div className="approval-preview"><dt>Exact preview</dt><dd><pre>{a.exactActionPreview}</pre></dd></div>
                  <div><dt>Affected resources</dt><dd>{a.affectedResources.join(', ') || 'None reported'}</dd></div>
                  <div><dt>Expected result</dt><dd>{a.expectedOutcome}</dd></div>
                  <div><dt>Reversal</dt><dd>{a.reversalMethod}</dd></div>
                  <div><dt>Expires</dt><dd>{new Date(a.expiresAt).toLocaleString()}</dd></div>
                </dl>

                {a.status === 'pending' && !isExpired && (
                  <label className="approval-note">
                    Decision note (optional)
                    <textarea
                      aria-label={`Decision note for ${a.title}`}
                      maxLength={500}
                      value={notes[a.id] ?? ''}
                      disabled={blocked}
                      onChange={e => setNotes({ ...notes, [a.id]: e.target.value })}
                    />
                    <small>{(notes[a.id] ?? '').length}/500</small>
                  </label>
                )}

                {isExpired && <p className="approval-warning">Expired approvals cannot be processed.</p>}
                {a.riskLevel === 'black' && <p className="approval-warning">Black-risk actions are prohibited and cannot be approved.</p>}
                {uncertain?.id === a.id && uncertain.sync === lastSync && (
                  <p className="approval-warning">Refresh state to reconcile this decision before retrying.</p>
                )}

                {/* NOTE: Approve must stay the first <button> inside <article> for tests/app.test.tsx */}
                <div className="approval-record-actions" onClick={e => e.stopPropagation()}>
                  <button
                    type="button"
                    className="approval-approve"
                    disabled={blocked || a.riskLevel === 'black'}
                    onClick={() => void decide(a, 'approve')}
                  >
                    {busy === a.id ? 'Awaiting acknowledgement…' : 'Approve'}
                  </button>
                  <button type="button" disabled={blocked} onClick={() => void decide(a, 'reject')}>Reject</button>
                  <button
                    type="button"
                    className="approval-open-task"
                    disabled={!tasks.some(t => t.id === a.taskId)}
                    onClick={() => (onInspectTask ?? selectTask)(a.taskId)}
                  >
                    Open task
                  </button>
                </div>
              </div>

              <aside>
                <p>Approving records this demonstration decision. It does not authorize native workspace execution. Rejecting records a refusal.</p>
                <details>
                  <summary>Technical details</summary>
                  <dl>
                    <dt>Record ID</dt><dd>{a.id}</dd>
                    <dt>Action type</dt><dd>{a.actionType}</dd>
                    <dt>Task ID</dt><dd>{a.taskId}</dd>
                    <dt>Agent ID</dt><dd>{a.requestedByAgentId}</dd>
                    <dt>Created</dt><dd>{new Date(a.createdAt).toLocaleString()}</dd>
                  </dl>
                </details>
                {a.status !== 'pending' && (
                  <details>
                    <summary>Reviewed decision</summary>
                    <dl>
                      <dt>Reviewed by</dt><dd>{a.reviewedBy ?? 'Not recorded'}</dd>
                      <dt>Reviewed at</dt><dd>{a.reviewedAt ? new Date(a.reviewedAt).toLocaleString() : 'Not recorded'}</dd>
                      <dt>Decision note</dt><dd>{a.decisionNote ?? 'Not recorded'}</dd>
                    </dl>
                  </details>
                )}
              </aside>
            </div>
          </article>
        )
      })}
    </div>
  )

  const approvedCount = scoped.filter(a => a.status === 'approved').length
  const rejectedOrExpiredCount = scoped.filter(a => ['rejected', 'expired', 'cancelled'].includes(a.status)).length

  return (
    <motion.div
      className={`approval-operations ${standalone ? 'approvals-workspace ws-obsidian-shell' : ''}`}
      initial={reducedMotion ? undefined : { opacity: 0 }}
      animate={{ opacity: 1 }}
      transition={{ duration: 0.2 }}
    >
      {standalone && (
        <WorkspaceAtmosphereCanvas
          variant="aura"
          accentHex={blackCount > 0 ? '#f87171' : pendingCount > 0 ? '#fbbf24' : '#34d399'}
          secondaryHex="#a78bfa"
          intensity={Math.min(1, pendingCount / 4)}
        />
      )}
      <header className="ap-command-bar">
        <div className="ap-bar-left">
          <div>
            <p className="eyebrow">Decision Command Center</p>
            <h1>Approval inbox</h1>
          </div>
          <div className="ap-pill-strip" aria-label="Approval queue posture">
            <span className={`ap-pill ${pendingCount > 0 ? 'is-warn' : 'is-emerald'}`}>
              {pendingCount > 0 ? <span className="ws-live-pulse is-amber" aria-hidden="true" /> : <i aria-hidden="true" />}
              {pendingCount} Pending
            </span>
            {blackCount > 0 && <span className="ap-pill is-bad"><i aria-hidden="true" />{blackCount} Prohibited</span>}
            <span className="ap-pill">{scoped.length} Total</span>
          </div>
        </div>
        <div className="ap-bar-right">
          {!onOpenPlanning && reviewQueueCount > 0 && (
            <Link to="/inbox" className="secondary" style={{ marginRight: 8 }}>
              Output Reviews ({reviewQueueCount}) →
            </Link>
          )}
          {onOpenPlanning ? (
            <button type="button" className="secondary" onClick={onOpenPlanning}>Review workspace authorization</button>
          ) : (
            <Link to="/runtime">Open Planning →</Link>
          )}
        </div>
      </header>

      {(stale || loading || !system || system.emergencyStop) && (
        <p className="approval-notice" role="status">
          {loading
            ? 'Loading approval state.'
            : system?.emergencyStop
              ? 'Emergency stop is active. Approval actions are blocked.'
              : !system
                ? 'System state is unavailable. Refresh before deciding.'
                : 'Last-known approval data may be outdated. Refresh before deciding.'}{' '}
          {error}
        </p>
      )}
      {message && <p className="approval-notice" role="status">{message}</p>}
      {decisionError && <p className="approval-notice approval-warning" role="alert">{decisionError}</p>}

      <div className="approval-toolbar">
        <label>
          Search approvals
          <input type="search" value={query} onChange={e => setQuery(e.target.value)} placeholder="Title, task, agent or identifier" />
        </label>
        <label>
          Status
          <select aria-label="Status" value={status} onChange={e => setStatus(e.target.value)}>
            {['all', 'pending', 'approved', 'rejected', 'expired', 'cancelled'].map(value => (
              <option key={value} value={value}>{value === 'all' ? 'All' : value}</option>
            ))}
          </select>
        </label>
        <label>
          Risk
          <select aria-label="Risk" value={risk} onChange={e => setRisk(e.target.value)}>
            {['all', 'green', 'yellow', 'orange', 'red', 'black'].map(value => (
              <option key={value} value={value}>{value === 'all' ? 'All' : value}</option>
            ))}
          </select>
        </label>
        <button
          type="button"
          disabled={refreshing || Boolean(busy)}
          onClick={async () => {
            setRefreshing(true)
            try { await refresh() } finally { setRefreshing(false) }
          }}
        >
          {refreshing ? 'Refreshing…' : 'Refresh state'}
        </button>
        <p className="approval-scope">{visible.length} of {scoped.length} records shown</p>
      </div>

      {standalone ? (
        <div className="ap-workspace-grid">
          <section className="ap-queue-panel" aria-label="Prioritized approval queue">
            {queueContent}
          </section>

          <aside className="ap-inspector-panel" aria-label="Decision impact & risk matrix">
            <div className="ap-insp-head">
              <p className="eyebrow">Risk &amp; Authorization Impact</p>
              <div className="ap-insp-title">{selectedApproval ? `Decision — ${selectedApproval.title}` : 'Decision Inspector'}</div>
            </div>

            <div className="ap-insp-scroll">
              <div className="ap-risk-matrix">
                <h3>Decision Queue Breakdown</h3>
                <div className="ap-queue-stats">
                  <div><small>Pending</small><strong style={{ color: '#fde68a' }}>{pendingCount}</strong></div>
                  <div><small>Approved</small><strong style={{ color: '#a7f3d0' }}>{approvedCount}</strong></div>
                  <div><small>Closed</small><strong>{rejectedOrExpiredCount}</strong></div>
                </div>
                <h3>Risk Tier Spectrum</h3>
                <div className="ap-risk-bar" aria-hidden="true">
                  {riskCounts.filter(r => r.count > 0).map(r => (
                    <div key={r.level} style={{ flex: r.count, background: r.color }} />
                  ))}
                </div>
                <div className="ap-risk-pills">
                  {riskCounts.map(r => (
                    <button
                      key={r.level}
                      type="button"
                      className={`ap-risk-chip ${risk === r.level ? 'is-active' : ''}`}
                      onClick={() => setRisk(risk === r.level ? 'all' : r.level)}
                    >
                      <span style={{ textTransform: 'capitalize' }}>
                        {r.level} risk · {riskTierLabel[r.level]}
                      </span>
                      <strong style={{ color: r.color }}>{r.count}</strong>
                    </button>
                  ))}
                </div>
              </div>

              {selectedApproval && (() => {
                const selectedTaskRecord = tasks.find(t => t.id === selectedApproval.taskId)
                const projectId = selectedTaskRecord?.projectId ?? null
                return (
                <div className="ap-selected-card">
                  {canOpenAgent ? (
                    <button
                      type="button"
                      className="ap-selected-agent"
                      onClick={() => selectAgent(selectedApproval.requestedByAgentId)}
                      style={{ background: 'none', border: 0, padding: 0, cursor: 'pointer', color: 'inherit', width: '100%', textAlign: 'left' }}
                    >
                      <AgentAvatar
                        id={selectedAgent?.id ?? selectedApproval.requestedByAgentId}
                        name={selectedAgent?.name ?? selectedApproval.requestedByAgentId}
                        size="sm"
                      />
                      <span>{selectedAgent?.name ?? selectedApproval.requestedByAgentId} →</span>
                    </button>
                  ) : (
                    <div className="ap-selected-agent">
                      <AgentAvatar
                        id={selectedAgent?.id ?? selectedApproval.requestedByAgentId}
                        name={selectedAgent?.name ?? selectedApproval.requestedByAgentId}
                        size="sm"
                      />
                      <span>{selectedAgent?.name ?? selectedApproval.requestedByAgentId}</span>
                    </div>
                  )}
                  <div className="ap-selected-kv">
                    {projectId && (
                      <div>
                        <small>Project</small>
                        <Link
                          to={`/projects?id=${encodeURIComponent(projectId)}`}
                          style={{ color: projectVisual(projectId).color, textDecoration: 'none', fontWeight: 550 }}
                        >
                          {projectTitle(projectId)} →
                        </Link>
                      </div>
                    )}
                    <div>
                      <small>Action classification</small>
                      <strong>{selectedApproval.actionType}</strong>
                    </div>
                    <div>
                      <small>Affected systems</small>
                      <span>{selectedApproval.affectedResources.join(', ') || 'None reported'}</span>
                    </div>
                    <div>
                      <small>Reversal guarantee</small>
                      <span>{selectedApproval.reversalMethod}</span>
                    </div>
                    <div>
                      <small>Authorization boundary</small>
                      <span>Demonstration decision queue only; native file/git actions enforce separate Planning review.</span>
                    </div>
                  </div>
                </div>
                )
              })()}
            </div>
          </aside>
        </div>
      ) : (
        queueContent
      )}
    </motion.div>
  )
}
