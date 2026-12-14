import { useRef, useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { NavIcon } from '../components/NavIcon'
import { useAppStore } from '../state/AppStore'
import '../styles/system-health.css'

function HealthRow({ label, value, tone = 'muted' }: { label: string; value: ReactNode; tone?: string }) {
  return <div className="system-health-row"><dt>{label}</dt><dd className={`system-value tone-${tone}`}>{value}</dd></div>
}

function ResourceGauge({ label, display, sub, pct, color }: { label: string; display: string; sub: string; pct: number | null; color: string }) {
  const safe = pct == null ? 0 : Math.max(0, Math.min(100, pct))
  return (
    <div className="sys-gauge-card">
      <div className="sys-gauge-ring">
        <svg viewBox="0 0 64 64" aria-hidden="true">
          <circle cx="32" cy="32" r="26" fill="none" stroke="rgba(255,255,255,0.08)" strokeWidth="5" />
          <circle
            cx="32"
            cy="32"
            r="26"
            fill="none"
            stroke={color}
            strokeWidth="5"
            strokeLinecap="round"
            pathLength="100"
            strokeDasharray={`${safe} 100`}
            transform="rotate(-90 32 32)"
          />
        </svg>
        <strong>{display}</strong>
      </div>
      <div style={{ minWidth: 0, display: 'grid', gap: 2 }}>
        <span style={{ fontSize: '0.8rem', fontWeight: 550, color: 'var(--text-secondary)' }}>{label}</span>
        <small style={{ fontSize: '0.72rem', color: 'var(--muted)' }}>{sub}</small>
      </div>
    </div>
  )
}

export function System() {
  const { system, auditEvents, connection, lastSync, error, resyncRequired, action, refresh } = useAppStore()
  const [message, setMessage] = useState('')
  const [controlError, setControlError] = useState('')
  const [busy, setBusy] = useState(false)
  const controlPending = useRef(false)
  const [refreshing, setRefreshing] = useState(false)
  const worker = system?.autonomousWorker
  const host = system?.hostResources
  const inference = worker?.inferenceMetrics
  const slots = system?.inferenceCapacity
  const observation = system?.githubObservationCapacity
  const publication = system?.githubPublicationCapacity
  const development = system?.developmentCapacity
  const stale = Boolean(error || resyncRequired || connection !== 'connected')
  const demoDisabled = busy || !system || system.emergencyStop || stale
  const unknown = 'Unavailable'
  const capacity = (value: number | null | undefined) => value == null ? unknown : `${(value / 1024 ** 3).toFixed(2)} GiB`
  const resourceBlockers = { cpu_busy: 'CPU busy', memory_low: 'Available memory low', storage_low: 'Available storage low', measurement_unavailable: 'Measurement unavailable' }
  const date = (value: string | null | undefined) => value ? new Date(value).toLocaleString() : 'Not recorded'
  const run = async (path: string, label: string, body?: unknown, confirmation?: string) => {
    if (controlPending.current || (path !== '/api/system/emergency-stop' && stale) || (confirmation && !window.confirm(confirmation))) return
    controlPending.current = true
    setBusy(true); setMessage(''); setControlError('')
    try { await action(path, body); setMessage(`${label} request acknowledged. Inspect the current state before further action.`) }
    catch (caught) { setControlError(`Request outcome could not be confirmed. Refresh state before retrying. ${caught instanceof Error ? caught.message : 'Control unavailable.'}`) }
    finally { controlPending.current = false; setBusy(false) }
  }
  const technical: [string, ReactNode][] = [
    ['Backend', system?.status ?? unknown], ['Storage', system?.storageBackend ?? unknown],
    ['Migration', system ? `${system.databaseRevision} (${system.schemaCurrent ? 'current' : 'stale'})` : unknown],
    ['Pending outbox', system?.outboxPendingCount ?? unknown], ['Exhausted outbox', system?.outboxExhaustedCount ?? unknown],
    ['Active workers', system?.activeWorkerCount ?? unknown], ['Active task leases', system?.activeLeaseCount ?? unknown],
    ['Expired task leases', system?.expiredLeaseCount ?? unknown], ['Stale workers', system?.staleWorkerCount ?? unknown],
    ['Worker identity', worker ? worker.workerActorId ?? 'Not configured' : unknown], ['Worker heartbeat', date(worker?.lastWorkerHeartbeat)],
    ['Last successful execution', date(worker?.lastSuccessfulExecutionAt)], ['Worker reason', worker?.reasonCode ?? 'None reported'],
    ['Context assembler', system?.contextAssembler?.state ?? unknown], ['Context assemblies', system?.contextAssembler?.totalAssemblies ?? unknown],
    ['Context review', system?.contextAssembler?.reviewRequiredAssemblies ?? unknown], ['Context redactions', system?.contextAssembler?.redactions ?? unknown],
    ['API schema', system?.apiSchemaVersion ?? unknown], ['Event session', system?.eventSessionId ?? unknown],
    ['Last startup', date(system?.lastStartupAt)], ['Last clean shutdown', date(system?.lastCleanShutdown)],
    ['Environment', system?.environment ?? unknown], ['PWA', window.matchMedia('(display-mode: standalone)').matches ? 'Installed' : 'Browser mode'],
  ]

  const recentEvents = [...(auditEvents ?? [])]
    .sort((a, b) => Date.parse(b.timestamp) - Date.parse(a.timestamp))
    .slice(0, 5)

  const opTone = system?.emergencyStop ? 'is-stopped' : stale || system?.status === 'degraded' ? 'is-warning' : ''
  const opText = system?.emergencyStop ? 'Emergency Stop' : system?.status === 'healthy' ? 'Operational' : system?.status ?? 'Unconfirmed'

  const cpuDisplay = host?.cpuPercent == null ? '—' : `${Math.round(host.cpuPercent)}%`
  const memDisplay = host?.availableMemoryBytes == null ? '—' : `${(host.availableMemoryBytes / 1024 ** 3).toFixed(1)}G`
  const memPct = host?.availableMemoryBytes == null ? null : Math.min(100, Math.round((host.availableMemoryBytes / (32 * 1024 ** 3)) * 100))
  const stoDisplay = host?.availableStorageBytes == null ? '—' : `${Math.round(host.availableStorageBytes / 1024 ** 3)}G`
  const stoPct = host?.availableStorageBytes == null ? null : Math.min(100, Math.round((host.availableStorageBytes / (256 * 1024 ** 3)) * 100))
  const slotDisplay = slots?.occupiedSlots == null ? '—' : `${slots.occupiedSlots} of ${slots.maximumConcurrentRequests}`
  const slotPct = slots?.occupiedSlots == null || !slots.maximumConcurrentRequests ? null : Math.round((slots.occupiedSlots / slots.maximumConcurrentRequests) * 100)

  const topoNodes = [
    { x: 30, y: 26, title: 'Host Machine', sub: host?.cpuPercent == null ? 'Telemetry unmeasured' : `${Math.round(host.cpuPercent)}% CPU · ${host.status}`, tone: host?.status === 'available' ? 'ok' : host?.status === 'constrained' ? 'warn' : 'bad', href: '#system-resources-title' },
    { x: 30, y: 112, title: 'Worker Supervisor', sub: system ? `${system.activeWorkerCount} active · ${system.staleWorkerCount} stale` : 'Unconfirmed', tone: system?.staleWorkerCount ? 'warn' : system?.activeWorkerCount ? 'ok' : 'warn', href: '#system-snapshot-title' },
    { x: 30, y: 198, title: 'Event Stream', sub: `WS · ${connection}`, tone: connection === 'connected' ? 'ok' : 'warn', href: '#system-sync-title' },
    { x: 365, y: 66, title: 'Jarvis API Hub', sub: system ? `${system.environment} · v${system.apiSchemaVersion}` : 'Offline', tone: system?.status === 'healthy' ? 'ok' : 'warn', href: '#system-development-title' },
    { x: 365, y: 158, title: 'Autonomous Worker', sub: worker ? `${worker.status} · ${worker.activeExecutionCount} running` : 'Unavailable', tone: worker?.enabled && worker.status === 'healthy' ? 'ok' : worker?.status === 'degraded' ? 'warn' : 'ok', href: '#system-local-title' },
    { x: 700, y: 66, title: 'SQLite / Outbox', sub: system ? `${system.storageBackend} · ${system.outboxPendingCount} pending` : 'Unconfirmed', tone: system?.databaseHealthy && !system?.outboxExhaustedCount ? 'ok' : 'bad', href: '#system-snapshot-title' },
    { x: 700, y: 158, title: 'Free-Tier Providers', sub: worker?.providerReady ? `${worker.modelExecutionMode.replaceAll('_', ' ')}` : 'Not configured', tone: worker?.providerReady ? 'ok' : 'warn', href: '/models' },
  ]

  return <div className="system-health-page">
    <header className="page-title">
      <div>
        <p className="eyebrow">Observability &amp; durable runtime</p>
        <h1>System</h1>
        <p>Runtime health, topology, capacity bounds, and operator safety controls.</p>
      </div>
      <div className="sys-header-badges">
        <span className={`sys-op-pill ${opTone}`}>{opText}</span>
        <a href="#system-controls-title" className="sys-top-safety">
          <NavIcon name="shield" />Safety Controls
        </a>
      </div>
    </header>

    <section className="system-attention" aria-label="System attention">
      {!system && <p role="alert">System health is unavailable. Refresh state to inspect current conditions.</p>}
      {stale && <p>Last-known data may be outdated. {error ?? (resyncRequired ? 'An event sequence gap needs reconciliation.' : 'The event stream is disconnected.')}</p>}
      {system?.emergencyStop && <p role="alert">Emergency stop is active. Review interrupted work before resuming.</p>}
      {system?.recoveryRequired && <p role="alert">An interrupted demonstration workflow is preserved at its last checkpoint. Review the state, then use Resume demo to continue safely.</p>}
      {Boolean(system?.outboxExhaustedCount) && <p role="alert">Outbox delivery is exhausted for {system?.outboxExhaustedCount} durable event{system?.outboxExhaustedCount === 1 ? '' : 's'}. The records remain stored for inspection.</p>}
      {Boolean(system?.expiredLeaseCount) && <p role="alert">{system?.expiredLeaseCount} expired task lease{system?.expiredLeaseCount === 1 ? ' is' : 's are'} awaiting recovery.</p>}
      {Boolean(system?.staleWorkerCount) && <p role="alert">{system?.staleWorkerCount} active worker heartbeat{system?.staleWorkerCount === 1 ? ' is' : 's are'} stale.</p>}
      {system && (!system.databaseHealthy || !system.schemaCurrent) && <p role="alert">Database connectivity or schema needs attention. Inspect the technical details and existing runtime diagnostics.</p>}
      {worker?.enabled && worker.status === 'degraded' && <p role="alert">Local execution is degraded. {worker.reasonCode?.replaceAll('_', ' ') ?? 'Inspect worker and provider readiness in Planning.'}</p>}
    </section>
    {message && <p className="system-command-message" role="status">{message}</p>}
    {controlError && <p className="system-command-error" role="alert">{controlError}</p>}

    <section className="sys-topology-panel" aria-label="System architecture topology">
      <div className="sys-panel-head">
        <h2>System Architecture Topology</h2>
        <small>Control plane relationships derived from active runtime status</small>
      </div>
      <div className="sys-topology-canvas">
        <svg viewBox="0 0 960 272" role="img" aria-label="System infrastructure topology">
          <defs>
            <linearGradient id="sysEdgeGrad" gradientUnits="userSpaceOnUse" x1="260" y1="0" x2="700" y2="0">
              <stop offset="0%" stopColor="#a78bfa" />
              <stop offset="100%" stopColor="#34d399" />
            </linearGradient>
          </defs>
          <path d="M 260 54 C 312 54, 312 94, 365 94" className="sys-flow-edge" />
          <path d="M 260 140 C 312 140, 312 94, 365 94" className="sys-flow-edge" />
          <path d="M 260 140 C 312 140, 312 186, 365 186" className="sys-flow-edge" />
          <path d="M 260 226 C 312 226, 312 110, 365 104" className="sys-flow-edge" />
          <path d="M 595 94 C 648 94, 648 94, 700 94" className="sys-flow-edge" />
          <path d="M 595 186 C 648 186, 648 186, 700 186" className="sys-flow-edge" />
          <path d="M 595 110 C 648 130, 648 158, 700 172" className="sys-flow-edge" />
          {topoNodes.map(node => (
            <foreignObject key={node.title} x={node.x} y={node.y} width={230} height={56}>
              {node.href.startsWith('/')
                ? (
                  <Link to={node.href} className="sys-topo-node">
                    <div><strong>{node.title}</strong><small>{node.sub}</small></div>
                    <span className={`sys-topo-dot ${node.tone}`} aria-hidden="true" />
                  </Link>
                )
                : (
                  <a href={node.href} className="sys-topo-node">
                    <div><strong>{node.title}</strong><small>{node.sub}</small></div>
                    <span className={`sys-topo-dot ${node.tone}`} aria-hidden="true" />
                  </a>
                )}
            </foreignObject>
          ))}
        </svg>
      </div>
    </section>

    <section className="sys-gauges-row" aria-label="Resource gauges">
      <ResourceGauge
        label="Host CPU"
        display={cpuDisplay}
        sub={host?.blockers.length ? 'Constrained' : host?.status === 'available' ? 'Bounded nominal' : 'Measurement needed'}
        pct={host?.cpuPercent ?? null}
        color="#a78bfa"
      />
      <ResourceGauge
        label="Available Memory"
        display={memDisplay}
        sub="Admission headroom"
        pct={memPct}
        color="#34d399"
      />
      <ResourceGauge
        label="Available Storage"
        display={stoDisplay}
        sub="SQLite + artifact disk"
        pct={stoPct}
        color="#60a5fa"
      />
      <ResourceGauge
        label="Inference Slots"
        display={slotDisplay}
        sub={slots?.status === 'waiting' ? 'Queue waiting' : 'Reserved concurrency'}
        pct={slotPct}
        color="#fbbf24"
      />
    </section>

    <section className="sys-obs-split" aria-label="Service telemetry and recovery timeline">
      <div className="system-health-panel">
        <h2>Service Status &amp; Capacity</h2>
        <p>Live concurrency reservations and native planning throughput.</p>
        <div className="sys-meter-list">
          <div className="sys-meter-row">
            <div className="sys-meter-head">
              <span>Development Task Admission</span>
              <small>{development?.admittedTasks != null ? `${development.admittedTasks} of ${development.maximumActiveTasks}` : unknown}</small>
            </div>
            <div className="sys-meter-track">
              <div className="sys-meter-fill" style={{ width: `${development?.admittedTasks != null && development.maximumActiveTasks ? Math.round((development.admittedTasks / development.maximumActiveTasks) * 100) : 0}%` }} />
            </div>
          </div>
          <div className="sys-meter-row">
            <div className="sys-meter-head">
              <span>Inference Slot Occupancy</span>
              <small>{slotDisplay}</small>
            </div>
            <div className="sys-meter-track">
              <div className="sys-meter-fill" style={{ width: `${slotPct ?? 0}%` }} />
            </div>
          </div>
          <div className="sys-meter-row">
            <div className="sys-meter-head">
              <span>Native Planning Success Rate</span>
              <small>{inference?.successfulExecutionRate != null ? `${Math.round(inference.successfulExecutionRate * 100)}%` : unknown}</small>
            </div>
            <div className="sys-meter-track">
              <div className="sys-meter-fill" style={{ width: `${inference?.successfulExecutionRate != null ? Math.round(inference.successfulExecutionRate * 100) : 0}%` }} />
            </div>
          </div>
          <div className="sys-meter-row">
            <div className="sys-meter-head">
              <span>Outbox Queue Backlog</span>
              <small>{system ? `${system.outboxPendingCount} queued` : unknown}</small>
            </div>
            <div className="sys-meter-track">
              <div className={`sys-meter-fill${system?.outboxExhaustedCount ? ' warn' : ''}`} style={{ width: `${system ? Math.min(100, system.outboxPendingCount * 10 + 12) : 0}%` }} />
            </div>
          </div>
        </div>
      </div>

      <div className="system-health-panel">
        <h2>Recovery &amp; System Event Timeline</h2>
        <p>Recent state transitions recorded by the Hub audit trail.</p>
        {!recentEvents.length
          ? <p className="muted" style={{ margin: 0 }}>No system events recorded in current snapshot.</p>
          : (
            <div className="sys-timeline-list">
              {recentEvents.map(ev => (
                <div className="sys-timeline-item" key={ev.id}>
                  <span className="sys-timeline-time">{new Date(ev.timestamp).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}</span>
                  <div className="sys-timeline-body">
                    <strong>{ev.summary}</strong>
                    <small>{ev.eventType}{ev.newState ? ` · ${ev.newState}` : ''}</small>
                  </div>
                </div>
              ))}
            </div>
          )}
      </div>
    </section>

    <div className="system-health-layout">
      <section className="system-health-panel" aria-labelledby="system-development-title"><h2 id="system-development-title">Development tasks</h2><p>Retryable tasks retain their reservation until resolved.</p><dl>
        <HealthRow label="Task admission" value={development?.status === 'available' ? 'Available' : development?.status === 'waiting' ? 'Waiting' : unknown}/>
        <HealthRow label="Reserved / configured" value={development?.admittedTasks == null ? unknown : `${development.admittedTasks} / ${development.maximumActiveTasks}`}/>
        <HealthRow label="Observed" value={date(development?.observedAt)}/>
      </dl></section>
      <section className="system-health-panel" aria-labelledby="system-slots-title"><h2 id="system-slots-title">Inference slots</h2><p>Held slots include requests awaiting safe failure recovery.</p><dl>
        <HealthRow label="Admission" value={slots?.status ?? unknown}/>
        <HealthRow label="Held / configured" value={slots?.occupiedSlots == null ? unknown : `${slots.occupiedSlots} / ${slots.maximumConcurrentRequests}`}/>
      </dl></section>
      {observation && <section className="system-health-panel" aria-labelledby="system-observation-title">
        <h2 id="system-observation-title">GitHub observation</h2>
        <p>Operator reads of check and review metadata after PR delivery.</p>
        <dl>
          <HealthRow label="Admission" value={observation.status === 'available' ? 'Available' : observation.status === 'waiting' ? 'Waiting' : unknown}/>
          <HealthRow label="Held / configured" value={observation.occupiedSlots == null ? unknown : `${observation.occupiedSlots} / ${observation.maximumConcurrentRequests}`}/>
          <HealthRow label="Observed" value={date(observation.observedAt)}/>
        </dl>
      </section>}
      {publication && <section className="system-health-panel" aria-labelledby="system-publication-title">
        <h2 id="system-publication-title">GitHub publication</h2>
        <dl>
          <HealthRow label="Admission" value={publication.status === 'available' ? 'Available' : publication.status === 'waiting' ? 'Waiting' : unknown}/>
          <HealthRow label="Held / configured" value={publication.occupiedSlots == null ? unknown : `${publication.occupiedSlots} / ${publication.maximumConcurrentRequests}`}/>
          <HealthRow label="Observed" value={date(publication.observedAt)}/>
        </dl>
      </section>}
      <section className="system-health-panel" aria-labelledby="system-inference-title"><h2 id="system-inference-title">Native inference</h2><p>Planning and review records updated in the last 24 hours.</p><dl>
        <HealthRow label="Recorded requests" value={inference?.recordedRequestCount ?? unknown}/>
        <HealthRow label="Recorded input tokens" value={inference?.recordedInputTokens ?? unknown}/>
        <HealthRow label="Recorded output tokens" value={inference?.recordedOutputTokens ?? unknown}/>
        <HealthRow label="Records with unmeasured usage" value={inference?.unknownUsageExecutionCount ?? unknown}/>
        <HealthRow label="Mean recorded latency" value={inference?.meanRecordedLatencyMs == null ? unknown : `${inference.meanRecordedLatencyMs.toFixed(2)} ms`}/>
        <HealthRow label="Execution completion rate" value={inference?.successfulExecutionRate == null ? unknown : `${(inference.successfulExecutionRate * 100).toFixed(1)}%`}/>
        <HealthRow label="Window start" value={date(inference?.windowStartedAt)}/>
        <HealthRow label="Observed" value={date(inference?.observedAt)}/>
      </dl></section>
      <section className="system-health-panel" aria-labelledby="system-resources-title"><h2 id="system-resources-title">Host resources</h2><p>Measured capacity for bounded admission. These measurements do not increase worker limits.</p><dl>
        <HealthRow label="CPU utilization" value={host?.cpuPercent == null ? unknown : `${host.cpuPercent.toFixed(1)}%`}/>
        <HealthRow label="Available memory" value={capacity(host?.availableMemoryBytes)}/>
        <HealthRow label="Available storage" value={capacity(host?.availableStorageBytes)}/>
        <HealthRow label="Resource admission" value={host?.status === 'available' ? 'Available' : host?.status === 'constrained' ? 'Deferred' : unknown}/>
        <HealthRow label="Last sample" value={date(host?.sampledAt)}/>
      </dl>{host?.blockers.map(code => <p key={code}>{resourceBlockers[code]}</p>)}</section>
      <section className="system-health-panel system-health-snapshot" aria-labelledby="system-snapshot-title"><h2 id="system-snapshot-title">Health snapshot</h2><p>{system ? `${stale ? 'Last-known' : 'Reported'} backend status: ${system.status}` : 'Current conditions have not been confirmed.'}</p><dl>
        <HealthRow label="Database" value={system ? system.databaseHealthy ? 'Reachable' : 'Unavailable' : unknown} tone={system ? system.databaseHealthy ? 'good' : 'danger' : 'muted'}/>
        <HealthRow label="Schema" value={system ? system.schemaCurrent ? 'Current' : 'Stale' : unknown} tone={system ? system.schemaCurrent ? 'good' : 'warning' : 'muted'}/>
        <HealthRow label="Workers" value={system ? `${system.activeWorkerCount} active / ${system.staleWorkerCount} stale` : unknown} tone={system?.staleWorkerCount ? 'warning' : 'muted'}/>
        <HealthRow label="Task leases" value={system ? `${system.activeLeaseCount} active / ${system.expiredLeaseCount} expired` : unknown} tone={system?.expiredLeaseCount ? 'warning' : 'muted'}/>
        <HealthRow label="Event delivery" value={system ? `${system.outboxPendingCount} pending / ${system.outboxExhaustedCount} exhausted` : unknown} tone={system?.outboxExhaustedCount ? 'danger' : 'muted'}/>
      </dl></section>
      <section className="system-health-panel system-health-controls" aria-labelledby="system-controls-title"><h2 id="system-controls-title">System controls</h2><p>Emergency stop blocks new execution and stops office movement. Review active work before resuming.</p><button className="system-stop" disabled={!system || busy || (system.emergencyStop && stale)} onClick={() => void run(system?.emergencyStop ? '/api/system/resume' : '/api/system/emergency-stop', system?.emergencyStop ? 'Resume system' : 'Emergency stop', undefined, system?.emergencyStop ? 'Resume the system? Review interrupted work first. Existing authorization and recovery rules still apply.' : 'Stop the system? New execution and office movement will stop. Inspect active work before resuming.')}>{busy ? 'Awaiting acknowledgement…' : system?.emergencyStop ? 'Resume system' : 'Emergency stop'}</button><small>Confirmation required. Existing authorization still applies. Refresh stale state before resuming.</small></section>
      <section className="system-health-panel system-local-execution" aria-labelledby="system-local-title"><h2 id="system-local-title">Local execution</h2><p>Explicitly queued local planning and its configured provider.</p><dl>
        <HealthRow label="Worker" value={worker?.status ?? unknown} tone={worker?.enabled && worker.status === 'degraded' ? 'warning' : 'muted'}/>
        <HealthRow label="Provider" value={worker ? worker.providerReady ? 'Ready' : 'Not ready' : unknown} tone={worker?.providerReady ? 'good' : 'muted'}/>
        <HealthRow label="Mode" value={worker?.modelExecutionMode?.replaceAll('_', ' ') ?? unknown}/>
      </dl><Link to="/runtime">Open Planning →</Link></section>
      <section className="system-health-panel system-sync" aria-labelledby="system-sync-title"><h2 id="system-sync-title">Synchronization</h2><p>Shared event stream and HTTP refresh.</p><dl><HealthRow label="Event stream" value={connection} tone={connection === 'connected' ? 'good' : 'warning'}/><HealthRow label="Last synchronized" value={lastSync ? date(lastSync) : 'Never'}/></dl><button disabled={refreshing} onClick={async () => { setRefreshing(true); try { await refresh() } finally { setRefreshing(false) } }}>{refreshing ? 'Refreshing…' : 'Refresh state'}</button></section>
    </div>
    <details className="system-health-panel system-technical"><summary>Technical details</summary><p>Reported contract, persistence and worker evidence.</p><dl className="details-grid">{technical.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl></details>
    <details className="system-health-panel system-demonstration"><summary>Demonstration controls</summary><p>Deterministic simulator scenarios. System emergency controls and native planning are above.</p>{system?.emergencyStop && <p>Demo controls are unavailable during emergency stop. Review and resume through System controls first.</p>}{stale && <p>Refresh state before using demonstration controls.</p>}<dl className="details-grid"><div><dt>Simulator</dt><dd>{system?.simulator.state ?? unknown}</dd></div><div><dt>Seed data</dt><dd>{system?.seedDataVersion ?? unknown}</dd></div><div><dt>Demonstration recovery</dt><dd>{system ? system.recoveryRequired ? 'Required' : 'Clear' : unknown}</dd></div><div><dt>Demonstration workflow</dt><dd>{system?.activeWorkflowRunId ?? 'None reported'}</dd></div><div><dt>Last demonstration checkpoint</dt><dd>{system?.lastCheckpointId ?? 'None reported'}</dd></div></dl><div className="system-demo-actions">
      <button disabled={demoDisabled} onClick={() => void run('/api/simulator/start', 'Start demo')}>Start demo</button><button disabled={demoDisabled} onClick={() => void run('/api/simulator/pause', 'Pause demo')}>Pause demo</button><button disabled={demoDisabled} onClick={() => void run('/api/simulator/resume', 'Resume demo')}>Resume demo</button><button disabled={demoDisabled} onClick={() => void run('/api/simulator/reset', 'Reset demo', undefined, 'Reset demonstration state? This clears the emergency-stop flag. Review existing tasks before resetting.')}>Reset demo</button><button disabled={demoDisabled} onClick={() => void run('/api/simulator/failure', 'Trigger Scout failure', { scenario: 'scout_research_failure' })}>Trigger Scout failure</button><button disabled={demoDisabled} onClick={() => void run('/api/simulator/approval', 'Trigger approval')}>Trigger approval</button>
    </div></details>
  </div>
}
