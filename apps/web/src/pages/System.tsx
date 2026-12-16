import { useEffect, useRef, useState, type CSSProperties, type ReactNode } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { motion } from 'motion/react'
import { Bot, Cloud, Cpu, Database, Network, Radio, Server, type LucideIcon } from 'lucide-react'
import { NavIcon } from '../components/NavIcon'
import { WorkspaceAtmosphereCanvas } from '../components/WorkspaceAtmosphereCanvas'
import { useAppStore } from '../state/AppStore'
import '../styles/system-health.css'

interface TopoNode {
  id: string
  x: number
  y: number
  title: string
  sub: string
  tone: 'ok' | 'warn' | 'bad'
  color: string
  icon: LucideIcon
  href: string
  linkLabel: string
  summary: string
  facts: [string, string][]
}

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
            strokeDasharray="100"
            strokeDashoffset={100 - safe}
            transform="rotate(-90 32 32)"
            className="sys-gauge-arc"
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
  const reducedMotion =
    typeof window !== 'undefined' && typeof window.matchMedia === 'function'
      ? Boolean(window.matchMedia('(prefers-reduced-motion: reduce)').matches)
      : false
  const { system, auditEvents = [], connection, lastSync, error, resyncRequired, action, refresh, selectTask } = useAppStore()
  const [searchParams] = useSearchParams()
  const requestedNode = searchParams.get('node')
  const [message, setMessage] = useState('')
  const [controlError, setControlError] = useState('')
  const [busy, setBusy] = useState(false)
  const controlPending = useRef(false)
  const [refreshing, setRefreshing] = useState(false)
  const [hoveredNodeId, setHoveredNodeId] = useState<string | null>(null)
  const [pickedNodeState, setPickedNodeState] = useState<{ param: string | null; id: string }>({
    param: requestedNode,
    id: requestedNode || 'hub',
  })
  const selectedNodeId = pickedNodeState.param === requestedNode ? pickedNodeState.id : (requestedNode || 'hub')
  const setSelectedNodeId = (id: string) => setPickedNodeState({ param: requestedNode, id })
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
    .slice(0, 4)

  const isShowcase = Boolean(import.meta.env?.VITE_SHOWCASE)
  const opTone = system?.emergencyStop ? 'is-stopped' : (stale && !isShowcase) || system?.status === 'degraded' ? 'is-warning' : ''
  const opText = system?.emergencyStop ? 'Emergency Stop' : system?.status === 'healthy' ? 'Operational' : system?.status ?? 'Unconfirmed'

  const cpuDisplay = host?.cpuPercent == null ? '—' : `${Math.round(host.cpuPercent)}%`
  const memDisplay = host?.availableMemoryBytes == null ? '—' : `${(host.availableMemoryBytes / 1024 ** 3).toFixed(1)}G`
  const memPct = host?.availableMemoryBytes == null ? null : Math.min(100, Math.round((host.availableMemoryBytes / (32 * 1024 ** 3)) * 100))
  const stoDisplay = host?.availableStorageBytes == null ? '—' : `${Math.round(host.availableStorageBytes / 1024 ** 3)}G`
  const stoPct = host?.availableStorageBytes == null ? null : Math.min(100, Math.round((host.availableStorageBytes / (256 * 1024 ** 3)) * 100))
  const slotDisplay = slots?.occupiedSlots == null ? '—' : `${slots.occupiedSlots} of ${slots.maximumConcurrentRequests}`
  const slotPct = slots?.occupiedSlots == null || !slots.maximumConcurrentRequests ? null : Math.round((slots.occupiedSlots / slots.maximumConcurrentRequests) * 100)

  const topoNodes: TopoNode[] = [
    {
      id: 'host',
      x: 24,
      y: 20,
      title: 'Host Machine',
      sub: host?.cpuPercent == null ? 'Telemetry unmeasured' : `${Math.round(host.cpuPercent)}% CPU · ${host.status}`,
      tone: host?.status === 'available' ? 'ok' : host?.status === 'constrained' ? 'warn' : 'bad',
      color: '#a78bfa',
      icon: Server,
      href: '#system-resources-title',
      linkLabel: 'Jump to Host resources ↓',
      summary: 'Bounded host telemetry gate for local task admission.',
      facts: [
        ['Admission gate', host?.status ?? 'unmeasured'],
        ['CPU sample', cpuDisplay],
        ['Memory headroom', memDisplay],
      ],
    },
    {
      id: 'supervisor',
      x: 24,
      y: 112,
      title: 'Worker Supervisor',
      sub: system ? `${system.activeWorkerCount} active · ${system.staleWorkerCount} stale` : 'Unconfirmed',
      tone: system?.staleWorkerCount ? 'warn' : system?.activeWorkerCount ? 'ok' : 'warn',
      color: '#34d399',
      icon: Cpu,
      href: '#system-snapshot-title',
      linkLabel: 'Jump to Health snapshot ↓',
      summary: 'Tracks active worker leases, heartbeats, and recovery fencing.',
      facts: [
        ['Workers running', system ? String(system.activeWorkerCount) : '—'],
        ['Active leases', system ? String(system.activeLeaseCount) : '—'],
        ['Expired leases', system ? String(system.expiredLeaseCount) : '—'],
      ],
    },
    {
      id: 'stream',
      x: 24,
      y: 204,
      title: 'Event Stream',
      sub: isShowcase ? 'Showcase replay' : `WS · ${connection}`,
      tone: isShowcase || connection === 'connected' ? 'ok' : 'warn',
      color: '#38bdf8',
      icon: Radio,
      href: '#system-sync-title',
      linkLabel: 'Jump to Synchronization ↓',
      summary: 'Real-time cursor-bounded WebSocket synchronization channel.',
      facts: [
        ['Transport', isShowcase ? 'Isolated showcase' : connection],
        ['Recent events', String(recentEvents.length)],
        ['Resync needed', resyncRequired ? 'Yes' : 'No'],
      ],
    },
    {
      id: 'hub',
      x: 332,
      y: 66,
      title: 'Jarvis API Hub',
      sub: system ? `${system.environment} · v${system.apiSchemaVersion}` : 'Offline',
      tone: system?.status === 'healthy' ? 'ok' : 'warn',
      color: '#8b5cf6',
      icon: Network,
      href: '#system-development-title',
      linkLabel: 'Jump to Development tasks ↓',
      summary: 'Authoritative control plane enforcing leases, approvals, and zero-cost bounds.',
      facts: [
        ['Runtime mode', system ? `env · ${system.environment}` : 'offline'],
        ['Schema status', system ? (system.schemaCurrent ? 'Up to date' : 'Needs migration') : '—'],
        ['Emergency stop', system?.emergencyStop ? 'ENGAGED' : 'Clear'],
      ],
    },
    {
      id: 'worker',
      x: 332,
      y: 162,
      title: 'Autonomous Worker',
      sub: worker ? `${worker.status} · ${worker.activeExecutionCount} running` : 'Unavailable',
      tone: worker?.enabled && worker.status === 'healthy' ? 'ok' : worker?.status === 'degraded' ? 'warn' : 'ok',
      color: '#22d3ee',
      icon: Bot,
      href: '/runtime',
      linkLabel: 'Inspect Planning workspace →',
      summary: 'Executes explicitly admitted bounded planning and review runs.',
      facts: [
        ['Worker state', worker?.status ?? 'unavailable'],
        ['Active runs', worker ? String(worker.activeExecutionCount) : '—'],
        ['Execution mode', worker?.modelExecutionMode?.replaceAll('_', ' ') ?? '—'],
      ],
    },
    {
      id: 'sqlite',
      x: 642,
      y: 66,
      title: 'SQLite / Outbox',
      sub: system ? `${system.storageBackend} · ${system.outboxPendingCount} queued` : 'Unconfirmed',
      tone: system?.databaseHealthy && !system?.outboxExhaustedCount ? 'ok' : 'bad',
      color: '#60a5fa',
      icon: Database,
      href: '#system-snapshot-title',
      linkLabel: 'Jump to Health snapshot ↓',
      summary: 'Durable WAL persistence with transactional event outbox.',
      facts: [
        ['Backend', system?.storageBackend ?? '—'],
        ['Storage headroom', stoDisplay],
        ['Pending outbox', system ? String(system.outboxPendingCount) : '—'],
      ],
    },
    {
      id: 'providers',
      x: 642,
      y: 162,
      title: 'Free-Tier Providers',
      sub: worker?.providerReady ? `${worker.modelExecutionMode.replaceAll('_', ' ')}` : 'Not configured',
      tone: worker?.providerReady ? 'ok' : 'warn',
      color: '#fbbf24',
      icon: Cloud,
      href: '/models',
      linkLabel: 'Inspect AI providers →',
      summary: 'Zero-cost ($0.00) inference routing with strict slot reservations.',
      facts: [
        ['Slot occupancy', slotDisplay],
        ['Cost ceiling', '$0.00 enforced'],
        ['Routing mode', worker?.modelExecutionMode?.replaceAll('_', ' ') ?? 'disabled'],
      ],
    },
  ]

  const topoEdges = [
    { id: 'e1', from: 'host', to: 'hub', d: 'M 244 48 C 288 48, 288 94, 332 94', color: '#a78bfa' },
    { id: 'e2', from: 'supervisor', to: 'hub', d: 'M 244 140 C 288 140, 288 94, 332 94', color: '#34d399' },
    { id: 'e3', from: 'supervisor', to: 'worker', d: 'M 244 140 C 288 140, 288 190, 332 190', color: '#34d399' },
    { id: 'e4', from: 'stream', to: 'hub', d: 'M 244 232 C 296 232, 290 112, 332 106', color: '#38bdf8' },
    { id: 'e5', from: 'hub', to: 'sqlite', d: 'M 552 94 C 597 94, 597 94, 642 94', color: '#8b5cf6' },
    { id: 'e6', from: 'worker', to: 'providers', d: 'M 552 190 C 597 190, 597 190, 642 190', color: '#22d3ee' },
    { id: 'e7', from: 'hub', to: 'providers', d: 'M 552 110 C 600 130, 598 164, 642 178', color: '#a78bfa' },
  ]

  const selectedNode = topoNodes.find(n => n.id === selectedNodeId) ?? topoNodes[3]!
  const SelectedNodeIcon = selectedNode.icon
  const focusNodeId = hoveredNodeId ?? selectedNodeId

  return <div className="system-health-page ws-obsidian-shell">
    <WorkspaceAtmosphereCanvas
      variant="telemetry"
      accentHex={system?.emergencyStop ? '#f87171' : '#38bdf8'}
      secondaryHex="#a78bfa"
      intensity={system?.emergencyStop ? 0.15 : Math.min(1, ((system?.activeWorkerCount ?? 0) + (slots?.occupiedSlots ?? 0)) / 6)}
    />
    <header className="sys-command-bar">
      <div className="sys-command-title">
        <div>
          <p className="eyebrow">Observability &amp; durable runtime</p>
          <h1>System</h1>
        </div>
        <span className={`sys-op-pill ${opTone}`}>
          {!system?.emergencyStop && system?.status === 'healthy' && !stale ? (
            <span className="ws-live-pulse" aria-hidden="true" />
          ) : (
            <span className="sys-op-dot" aria-hidden="true" />
          )}
          {opText}
        </span>
        <div className="sys-inline-meta">
          <span><strong>{system?.activeWorkerCount ?? '—'}</strong> workers</span>
          <span aria-hidden="true">·</span>
          <span>CPU <strong>{cpuDisplay}</strong></span>
          <span aria-hidden="true">·</span>
          <span>Slots <strong>{slotDisplay}</strong></span>
          {isShowcase && <span className="sys-showcase-pill">Read-only showcase telemetry</span>}
        </div>
      </div>
      <div className="sys-header-badges">
        <Link to="/models" className="sys-top-link">
          AI Providers →
        </Link>
        <a
          href="#system-controls-title"
          className="sys-top-safety"
          onClick={e => {
            e.preventDefault()
            document.getElementById('system-controls-title')?.scrollIntoView?.({ behavior: 'smooth', block: 'start' })
          }}
        >
          <NavIcon name="shield" />Safety Controls
        </a>
      </div>
    </header>

    <section className="system-attention" aria-label="System attention">
      {!system && <p role="alert">System health is unavailable. Refresh state to inspect current conditions.</p>}
      {stale && !isShowcase && <p>Last-known data may be outdated. {error ?? (resyncRequired ? 'An event sequence gap needs reconciliation.' : 'The event stream is disconnected.')}</p>}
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

    <div className="sys-viewport-split">
      <div className="sys-left-scroll">
        <section className="sys-topology-panel" aria-label="System architecture topology">
          <div className="sys-panel-head">
            <div>
              <h2>System Architecture Topology</h2>
              <small>Interactive control-plane mesh · Select any node to inspect live telemetry</small>
            </div>
            <span className="sys-mesh-badge">{system?.emergencyStop ? 'Halted' : 'Active mesh'}</span>
          </div>
          <div className="sys-topology-canvas">
            <svg viewBox="0 0 886 276" role="img" aria-label="System infrastructure topology">
              <defs>
                <radialGradient id="sysMeshGlow" cx="50%" cy="50%" r="55%">
                  <stop offset="0%" stopColor="#8b5cf6" stopOpacity="0.14" />
                  <stop offset="100%" stopColor="#07080f" stopOpacity="0" />
                </radialGradient>
              </defs>
              <rect width="886" height="276" fill="url(#sysMeshGlow)" />
              {topoEdges.map(edge => {
                const highlighted = focusNodeId === edge.from || focusNodeId === edge.to
                return (
                  <g key={edge.id} style={{ opacity: hoveredNodeId && !highlighted ? 0.24 : 1, transition: 'opacity 160ms ease' }}>
                    <path
                      d={edge.d}
                      fill="none"
                      stroke={edge.color}
                      strokeWidth={highlighted ? 2.2 : 1.5}
                      strokeOpacity={highlighted ? 0.9 : 0.45}
                      className="sys-mesh-edge"
                    />
                    {!reducedMotion && !system?.emergencyStop && (
                      <circle r={highlighted ? 3.3 : 2.5} fill={edge.color} className="sys-mesh-packet">
                        <animateMotion dur={highlighted ? '2.2s' : '3.6s'} repeatCount="indefinite" path={edge.d} />
                      </circle>
                    )}
                  </g>
                )
              })}
              {topoNodes.map(node => {
                const Icon = node.icon
                const isSelected = selectedNodeId === node.id
                const isNeighbor = !hoveredNodeId || hoveredNodeId === node.id || topoEdges.some(e => (e.from === hoveredNodeId && e.to === node.id) || (e.to === hoveredNodeId && e.from === node.id))
                const nodeStyle = { '--node-color': node.color } as CSSProperties
                return (
                  <foreignObject key={node.id} x={node.x} y={node.y} width={220} height={58} className="sys-node-fo" style={{ opacity: isNeighbor ? 1 : 0.45, transition: 'opacity 160ms ease' }}>
                    <button
                      type="button"
                      style={nodeStyle}
                      className={`sys-topo-node${isSelected ? ' is-selected' : ''}`}
                      aria-pressed={isSelected}
                      onMouseEnter={() => setHoveredNodeId(node.id)}
                      onMouseLeave={() => setHoveredNodeId(null)}
                      onClick={() => setSelectedNodeId(node.id)}
                    >
                      <span className="sys-topo-icon" aria-hidden="true">
                        <Icon size={17} strokeWidth={1.9} />
                      </span>
                      <div className="sys-topo-copy">
                        <strong>{node.title}</strong>
                        <small>{node.sub}</small>
                      </div>
                      <span className={`sys-topo-dot ${node.tone}`} aria-hidden="true" />
                    </button>
                  </foreignObject>
                )
              })}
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
            <div className="sys-panel-head" style={{ marginBottom: 4 }}>
              <h2>Recovery &amp; System Event Timeline</h2>
              <Link to="/audit" className="sys-timeline-all">Activity →</Link>
            </div>
            <p>Recent state transitions recorded by the Hub audit trail.</p>
            {!recentEvents.length
              ? <p className="muted" style={{ margin: 0 }}>No system events recorded in current snapshot.</p>
              : (
                <div className="sys-timeline-list">
                  {recentEvents.map(ev => (
                    <div className="sys-timeline-item" key={ev.id}>
                      <span className="sys-timeline-time">{new Date(ev.timestamp).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}</span>
                      <div className="sys-timeline-body">
                        {ev.taskId && selectTask ? (
                          <button type="button" className="sys-timeline-link" onClick={() => selectTask(ev.taskId!)}>
                            <strong>{ev.summary}</strong>
                          </button>
                        ) : (
                          <Link to={`/audit?event=${encodeURIComponent(ev.id)}`} className="sys-timeline-link">
                            <strong>{ev.summary}</strong>
                          </Link>
                        )}
                        <small>{ev.eventType}{ev.newState ? ` · ${ev.newState}` : ''}</small>
                      </div>
                    </div>
                  ))}
                </div>
              )}
          </div>
        </section>
      </div>

      <div className="sys-right-scroll" aria-label="Node inspector and system diagnostics">
        <motion.aside
          key={selectedNode.id}
          initial={{ opacity: 0.78, y: 4 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.14 }}
          className="sys-node-inspector"
          style={{ '--node-color': selectedNode.color } as CSSProperties}
          aria-label="Selected infrastructure node"
        >
          <div className="sys-inspector-eyebrow">
            <span>Node Inspector</span>
            <span className={`sys-inspector-tone tone-${selectedNode.tone}`}>
              {selectedNode.tone === 'ok' ? 'Healthy' : selectedNode.tone === 'warn' ? 'Attention' : 'Alert'}
            </span>
          </div>
          <div className="sys-inspector-head">
            <span className="sys-topo-icon sys-topo-icon-lg" aria-hidden="true">
              <SelectedNodeIcon size={20} strokeWidth={1.9} />
            </span>
            <div>
              <strong>{selectedNode.title}</strong>
              <small>{selectedNode.sub}</small>
            </div>
          </div>
          <p className="sys-inspector-desc">{selectedNode.summary}</p>
          <dl className="sys-inspector-facts">
            {selectedNode.facts.map(([k, v]) => (
              <div key={k}><dt>{k}</dt><dd>{v}</dd></div>
            ))}
          </dl>
          <div className="sys-inspector-foot">
            {selectedNode.href.startsWith('/') ? (
              <Link to={selectedNode.href} className="secondary">{selectedNode.linkLabel}</Link>
            ) : (
              <a
                href={selectedNode.href}
                className="secondary"
                onClick={e => {
                  e.preventDefault()
                  document.getElementById(selectedNode.href.slice(1))?.scrollIntoView?.({ behavior: 'smooth', block: 'start' })
                }}
              >
                {selectedNode.linkLabel}
              </a>
            )}
          </div>
        </motion.aside>

        <section className="system-health-panel system-health-controls" aria-labelledby="system-controls-title"><h2 id="system-controls-title">System controls</h2><p>Emergency stop blocks new execution and stops office movement. Review active work before resuming.</p><button className="system-stop" disabled={!system || busy || (system.emergencyStop && stale)} onClick={() => void run(system?.emergencyStop ? '/api/system/resume' : '/api/system/emergency-stop', system?.emergencyStop ? 'Resume system' : 'Emergency stop', undefined, system?.emergencyStop ? 'Resume the system? Review interrupted work first. Existing authorization and recovery rules still apply.' : 'Stop the system? New execution and office movement will stop. Inspect active work before resuming.')}>{busy ? 'Awaiting acknowledgement…' : system?.emergencyStop ? 'Resume system' : 'Emergency stop'}</button><small>Confirmation required. Existing authorization still applies. Refresh stale state before resuming.</small></section>

        <div className="system-health-layout">
          <section className="system-health-panel system-health-snapshot" aria-labelledby="system-snapshot-title"><h2 id="system-snapshot-title">Health snapshot</h2><p>{system ? `${stale ? 'Last-known' : 'Reported'} backend status: ${system.status}` : 'Current conditions have not been confirmed.'}</p><dl>
            <HealthRow label="Database" value={system ? system.databaseHealthy ? 'Reachable' : 'Unavailable' : unknown} tone={system ? system.databaseHealthy ? 'good' : 'danger' : 'muted'}/>
            <HealthRow label="Schema" value={system ? system.schemaCurrent ? 'Current' : 'Stale' : unknown} tone={system ? system.schemaCurrent ? 'good' : 'warning' : 'muted'}/>
            <HealthRow label="Workers" value={system ? `${system.activeWorkerCount} active / ${system.staleWorkerCount} stale` : unknown} tone={system?.staleWorkerCount ? 'warning' : 'muted'}/>
            <HealthRow label="Task leases" value={system ? `${system.activeLeaseCount} active / ${system.expiredLeaseCount} expired` : unknown} tone={system?.expiredLeaseCount ? 'warning' : 'muted'}/>
            <HealthRow label="Event delivery" value={system ? `${system.outboxPendingCount} pending / ${system.outboxExhaustedCount} exhausted` : unknown} tone={system?.outboxExhaustedCount ? 'danger' : 'muted'}/>
          </dl></section>
          <section className="system-health-panel" aria-labelledby="system-resources-title"><h2 id="system-resources-title">Host resources</h2><p>Measured capacity for bounded admission. These measurements do not increase worker limits.</p><dl>
            <HealthRow label="CPU utilization" value={host?.cpuPercent == null ? unknown : `${host.cpuPercent.toFixed(1)}%`}/>
            <HealthRow label="Available memory" value={capacity(host?.availableMemoryBytes)}/>
            <HealthRow label="Available storage" value={capacity(host?.availableStorageBytes)}/>
            <HealthRow label="Resource admission" value={host?.status === 'available' ? 'Available' : host?.status === 'constrained' ? 'Deferred' : unknown}/>
            <HealthRow label="Last sample" value={date(host?.sampledAt)}/>
          </dl>{host?.blockers.map(code => <p key={code}>{resourceBlockers[code]}</p>)}</section>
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
    </div>
  </div>
}
