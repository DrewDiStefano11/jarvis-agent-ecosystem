import { useEffect, useId, useMemo, useRef, useState, type CSSProperties, type FormEvent } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { motion, useReducedMotion } from 'motion/react'
import { AgentAvatar, agentVisual } from '../components/AgentAvatar'
import { NavIcon } from '../components/NavIcon'
import { WorkspaceAtmosphereCanvas } from '../components/WorkspaceAtmosphereCanvas'
import { useAppStore } from '../state/AppStore'
import { projectVisual } from '../state/projectVisual'
import { Progress, Status } from '../components/Status'
import { IdentityWorkforce } from '../components/IdentityWorkforce'
import { AgentCatalog } from '../components/AgentCatalog'
import type { Agent } from '../types/contracts'
import { demonstrationStatuses, filterDemonstrationAgents, type DemonstrationKind } from './agents/demonstration'
import '../styles/agents-workspace.css'

function MetricDonut({
  pct,
  label,
  fromColor,
  toColor,
}: {
  pct: number
  label: string
  fromColor: string
  toColor: string
}) {
  const uid = useId().replace(/[^a-zA-Z0-9_-]/g, '')
  const safe = Number.isFinite(pct) ? Math.max(0, Math.min(100, pct)) : 0
  return (
    <div className="inspector-ring-card" title={`${label}: ${safe.toFixed(1)}%`}>
      <div className="inspector-ring-wrap">
        <svg viewBox="0 0 88 88" aria-hidden="true">
          <defs>
            <linearGradient id={`${uid}-grad`} x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stopColor={fromColor} />
              <stop offset="100%" stopColor={toColor} />
            </linearGradient>
          </defs>
          <circle cx="44" cy="44" r="35" fill="none" stroke="rgba(255,255,255,0.08)" strokeWidth="6" />
          <circle
            cx="44"
            cy="44"
            r="35"
            fill="none"
            stroke={`url(#${uid}-grad)`}
            strokeWidth="6"
            strokeLinecap="round"
            pathLength="100"
            strokeDasharray="100"
            strokeDashoffset={100 - safe}
            transform="rotate(-90 44 44)"
            className="agents-ring-arc"
          />
        </svg>
        <strong>{safe.toFixed(1)}%</strong>
      </div>
      <span>{label}</span>
    </div>
  )
}

function ReliabilityRing({ pct, color = '#a78bfa' }: { pct: number; color?: string }) {
  const safe = Number.isFinite(pct) ? Math.max(0, Math.min(100, pct)) : 0
  return (
    <div className="agent-reliability-ring" title={`Simulated reliability ${safe}%`}>
      <svg viewBox="0 0 44 44" aria-hidden="true">
        <circle cx="22" cy="22" r="18" fill="none" stroke="rgba(255,255,255,0.08)" strokeWidth="3.2" />
        <circle
          cx="22"
          cy="22"
          r="18"
          fill="none"
          stroke={color}
          strokeWidth="3.2"
          strokeLinecap="round"
          pathLength="100"
          strokeDasharray={`${safe} 100`}
          transform="rotate(-90 22 22)"
        />
      </svg>
      <span>{safe}%</span>
    </div>
  )
}

function stateTone(status: Agent['status']) {
  if (['failed', 'offline'].includes(status)) return 'danger'
  if (['waiting_for_approval', 'paused'].includes(status)) return 'warning'
  if (status === 'idle' || status === 'completed') return 'idle'
  return 'active'
}

export function Agents() {
  const reducedMotion = useReducedMotion()
  const { agents = [], departments = [], tasks = [], auditEvents = [], action, selectAgent, selectTask, loading, error, runtime } = useAppStore()
  const [searchParams] = useSearchParams()
  const requestedAgentId = searchParams.get('agent') ?? ''
  const [showForm, setShowForm] = useState(false)
  const [busy, setBusy] = useState(false)
  const [formError, setFormError] = useState('')
  const [message, setMessage] = useState('')
  const [query, setQuery] = useState('')
  const [status, setStatus] = useState('')
  const [departmentId, setDepartmentId] = useState('')
  const [kind, setKind] = useState<DemonstrationKind>('')
  const [constellationDept, setConstellationDept] = useState('')
  const [pickedAgentState, setPickedAgentState] = useState<{ param: string; id: string }>({
    param: requestedAgentId,
    id: requestedAgentId,
  })
  const focusedAgentId = pickedAgentState.param === requestedAgentId ? pickedAgentState.id : requestedAgentId
  const setFocusedAgentId = (id: string) => setPickedAgentState({ param: requestedAgentId, id })
  const [hoveredAgentId, setHoveredAgentId] = useState<string | null>(null)
  const formRef = useRef<HTMLFormElement>(null)
  const statuses = useMemo(() => [...new Set([...demonstrationStatuses(agents), ...(status ? [status] : [])])].sort(), [agents, status])
  const visible = useMemo(
    () => filterDemonstrationAgents(agents, departments, tasks, { query, status, departmentId, kind }),
    [agents, departments, tasks, query, status, departmentId, kind],
  )
  const filtersActive = Boolean(query.trim() || status || departmentId || kind)
  useEffect(() => {
    if (!showForm) return
    formRef.current?.querySelector<HTMLInputElement>('input[name="name"]')?.focus()
  }, [showForm])

  const create = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (busy) return
    const data = new FormData(event.currentTarget)
    setBusy(true); setFormError(''); setMessage('')
    try {
      await action('/api/agents/temporary', { name: data.get('name'), role: data.get('role'), departmentId: data.get('department') })
      setShowForm(false)
      setMessage('Temporary demonstration agent saved. It is not a runtime identity and it is not available for planning.')
    } catch (caught) { setFormError(caught instanceof Error ? caught.message : 'Temporary demonstration agent creation failed') }
    finally { setBusy(false) }
  }

  const totalCount = agents.length
  const activeAgentsCount = agents.filter(a => !['idle', 'offline', 'completed', 'failed'].includes(a.status)).length
  const blockedOrWaitingCount = agents.filter(a => ['failed', 'waiting_for_approval', 'paused'].includes(a.status)).length
  const meanReliability = totalCount
    ? ((agents.reduce((sum, a) => sum + (a.performance?.reliabilityScore ?? 0), 0) / totalCount) * 100).toFixed(1)
    : '0.0'

  // Position hierarchy up to 3 tiers cleanly filling 820x408 constellation canvas
  const layoutNodes = useMemo(() => {
    const pos = new Map<string, { x: number; y: number; isRoot: boolean }>()
    if (!agents.length) return pos
    const roots = agents.filter(a => !a.managerId || !agents.some(m => m.id === a.managerId))
    const rootSet = new Set(roots.map(r => r.id))
    const mid = agents.filter(a => a.managerId && rootSet.has(a.managerId))
    const midSet = new Set(mid.map(m => m.id))
    const leaves = agents.filter(a => !rootSet.has(a.id) && !midSet.has(a.id))

    const placeRow = (list: Agent[], y: number, isRoot = false) => {
      if (!list.length) return
      const margin = list.length <= 2 ? 104 : 18
      const span = 820 - margin * 2
      const step = span / Math.max(list.length, 1)
      list.forEach((item, idx) => {
        pos.set(item.id, { x: Math.round(margin + step * idx + step / 2), y, isRoot })
      })
    }
    placeRow(roots, 42, true)
    placeRow(mid, leaves.length ? 168 : 206)
    placeRow(leaves, 296)
    return pos
  }, [agents])

  const focusedAgent =
    agents.find(a => a.id === focusedAgentId)
    ?? agents.find(a => a.id === 'forge')
    ?? agents.find(a => a.status !== 'idle')
    ?? agents[0]
    ?? null

  const focusedTask = focusedAgent?.currentTaskId
    ? tasks.find(t => t.id === focusedAgent.currentTaskId)
    : undefined
  const focusedDept = focusedAgent
    ? departments.find(d => d.id === focusedAgent.departmentId)?.name ?? focusedAgent.departmentId
    : ''
  const focusedVisual = focusedAgent ? agentVisual(focusedAgent.id) : null
  const focusedRelPct = focusedAgent ? (focusedAgent.performance?.reliabilityScore ?? 0) * 100 : 0
  const focusedCompPct = focusedAgent ? (focusedAgent.performance?.completionRate ?? 0) * 100 : 0
  const focusedTasks = useMemo(
    () => (focusedAgent ? tasks.filter(t => t.assignedAgentIds.includes(focusedAgent.id)) : []),
    [focusedAgent, tasks],
  )
  const focusedProjects = useMemo(
    () => [...new Set(focusedTasks.map(t => t.projectId).filter((id): id is string => Boolean(id)))],
    [focusedTasks],
  )
  const focusedEventCount = useMemo(
    () => (focusedAgent ? auditEvents.filter(e => e.actorAgentId === focusedAgent.id).length : 0),
    [focusedAgent, auditEvents],
  )
  const jumpToSection = (id: string) => {
    document.getElementById(id)?.scrollIntoView?.({ behavior: 'smooth', block: 'start' })
  }

  return <div className="agents-page ws-obsidian-shell">
    <WorkspaceAtmosphereCanvas
      variant="lattice"
      accentHex={focusedVisual?.color ?? '#a78bfa'}
      secondaryHex="#38bdf8"
      intensity={totalCount ? Math.min(1, activeAgentsCount / 6) : 0.15}
    />
    <header className="agents-command-bar">
      <div className="agents-command-title">
        <div>
          <p className="eyebrow">AI Workforce Command Center</p>
          <h1>Agents</h1>
        </div>
        <div className="agents-inline-telemetry" aria-label="Workforce telemetry">
          <span className={activeAgentsCount > 0 ? 'ws-live-pulse' : 'agents-telemetry-dot'} aria-hidden="true" />
          <span><strong>{totalCount}</strong> operators</span>
          <span aria-hidden="true">·</span>
          <span><strong>{activeAgentsCount}</strong> active</span>
          <span aria-hidden="true">·</span>
          <span><strong>{meanReliability}%</strong> reliability</span>
          {blockedOrWaitingCount > 0 && (
            <>
              <span aria-hidden="true">·</span>
              <span className="agents-telemetry-warn">{blockedOrWaitingCount} gate</span>
            </>
          )}
        </div>
      </div>

      <div className="agents-command-actions">
        <div className="agents-dept-pills" role="group" aria-label="Filter constellation by department">
          <button
            type="button"
            aria-pressed={constellationDept === ''}
            onClick={() => setConstellationDept('')}
          >
            All
          </button>
          {departments.map(dept => (
            <button
              key={dept.id}
              type="button"
              aria-pressed={constellationDept === dept.id}
              onClick={() => setConstellationDept(current => (current === dept.id ? '' : dept.id))}
            >
              {dept.name.replace('System ', '').replace(' & Business', '').replace(' & Apps', '')}
            </button>
          ))}
        </div>
        <a href="#runtime-identities" className="agents-register-pill" onClick={e => { e.preventDefault(); jumpToSection('runtime-identities') }}>
          + Runtime registry ({runtime.identities.length})
        </a>
        <button type="button" className="agents-register-pill" onClick={() => jumpToSection('demonstration-agents')}>
          Demo roster
        </button>
      </div>
    </header>

    <div className="agents-viewport-split">
      <div className="agents-main-scroll">
        {agents.length > 0 && (
          <section id="constellation-stage" className="agents-constellation-panel" aria-label="Workforce Command Constellation">
            <div className="agents-panel-head">
              <div>
                <h2>Workforce Command Constellation</h2>
                <p>Interactive tier topology. Select an operator medallion to inspect execution and telemetry.</p>
              </div>
              <span className="agents-constellation-hint">Simulator roster · {runtime.identities.length} runtime identities below</span>
            </div>

            <div className="agents-constellation-canvas">
              <svg viewBox="0 0 820 388" preserveAspectRatio="xMidYMid meet" role="img" aria-label="Workforce hierarchy constellation graph">
                <defs>
                  <radialGradient id="constellationAura" cx="50%" cy="46%" r="54%">
                    <stop offset="0%" stopColor="#7c3aed" stopOpacity="0.18" />
                    <stop offset="55%" stopColor="#38bdf8" stopOpacity="0.06" />
                    <stop offset="100%" stopColor="#080910" stopOpacity="0" />
                  </radialGradient>
                </defs>

                <rect width="820" height="388" fill="url(#constellationAura)" />
                <circle cx="410" cy="194" r="88" fill="none" stroke="rgba(255,255,255,0.05)" strokeWidth="1" />
                <circle cx="410" cy="194" r="160" fill="none" stroke="rgba(255,255,255,0.04)" strokeWidth="1" />
                <circle cx="410" cy="194" r="236" fill="none" stroke="rgba(255,255,255,0.03)" strokeWidth="1" />
                <line x1="410" y1="10" x2="410" y2="378" stroke="rgba(255,255,255,0.035)" strokeWidth="1" />
                <line x1="20" y1="194" x2="800" y2="194" stroke="rgba(255,255,255,0.035)" strokeWidth="1" />

                {agents.map(agent => {
                  if (!agent.managerId) return null
                  const from = layoutNodes.get(agent.managerId)
                  const to = layoutNodes.get(agent.id)
                  if (!from || !to) return null
                  const startY = from.y + (from.isRoot ? 62 : 66)
                  const endY = to.y - (to.isRoot ? 34 : 30)
                  const midY = Math.round((startY + endY) / 2)
                  const pathD = `M ${from.x} ${startY} C ${from.x} ${midY}, ${to.x} ${midY}, ${to.x} ${endY}`
                  const vis = agentVisual(agent.id)
                  const activeTone = stateTone(agent.status) === 'active'
                  const highlighted =
                    hoveredAgentId === agent.id ||
                    hoveredAgentId === agent.managerId ||
                    focusedAgent?.id === agent.id ||
                    focusedAgent?.id === agent.managerId
                  const dimmed = Boolean(
                    constellationDept &&
                    agent.departmentId !== constellationDept &&
                    agents.find(m => m.id === agent.managerId)?.departmentId !== constellationDept,
                  )
                  return (
                    <g key={`${agent.managerId}-${agent.id}`} opacity={dimmed ? 0.2 : 1}>
                      <path
                        d={pathD}
                        fill="none"
                        stroke={vis.color}
                        strokeOpacity={highlighted ? 0.94 : 0.56}
                        strokeWidth={highlighted ? 2.2 : 1.5}
                        className="constellation-edge"
                      />
                      {!reducedMotion && activeTone && (
                        <circle r="3.2" fill={vis.color} className="constellation-packet">
                          <animateMotion dur={highlighted ? '2.4s' : '3.8s'} repeatCount="indefinite" path={pathD} />
                        </circle>
                      )}
                    </g>
                  )
                })}

                {agents.map(agent => {
                  const pt = layoutNodes.get(agent.id)
                  if (!pt) return null
                  const vis = agentVisual(agent.id)
                  const Icon = vis.icon
                  const tone = stateTone(agent.status)
                  const isSelected = focusedAgent?.id === agent.id
                  const hoverRelated =
                    !hoveredAgentId ||
                    hoveredAgentId === agent.id ||
                    hoveredAgentId === agent.managerId ||
                    agents.find(a => a.id === hoveredAgentId)?.managerId === agent.id
                  const dimmed = Boolean(
                    (constellationDept && agent.departmentId !== constellationDept) ||
                    !hoverRelated,
                  )
                  const w = 136
                  const h = 108
                  const discRadius = pt.isRoot ? 30 : 26
                  const medStyle = {
                    '--medallion-color': vis.color,
                    '--medallion-glow': vis.glow,
                    '--medallion-bg': vis.softBg,
                  } as CSSProperties

                  return (
                    <foreignObject
                      key={agent.id}
                      x={Math.max(4, Math.min(820 - w - 4, pt.x - w / 2))}
                      y={Math.max(4, Math.min(388 - h - 2, pt.y - discRadius))}
                      width={w}
                      height={h}
                      className="constellation-node-fo"
                    >
                      <button
                        type="button"
                        style={medStyle}
                        className={`constellation-medallion${pt.isRoot ? ' is-root' : ''}${isSelected ? ' is-selected' : ''}${dimmed ? ' is-dimmed' : ''}`}
                        onMouseEnter={() => setHoveredAgentId(agent.id)}
                        onMouseLeave={() => setHoveredAgentId(null)}
                        onClick={() => setFocusedAgentId(agent.id)}
                        onDoubleClick={() => selectAgent(agent.id)}
                        aria-pressed={isSelected}
                      >
                        <span className="medallion-disc">
                          <span className="medallion-ring-outer" aria-hidden="true" />
                          <span className="medallion-icon-core" aria-hidden="true">
                            <Icon strokeWidth={1.85} />
                          </span>
                          <span className={`medallion-status-dot state-${tone}`} aria-hidden="true" />
                        </span>
                        <strong className="medallion-name">{agent.name}</strong>
                        <small className="medallion-role">{vis.roleTag} · {agent.status.replaceAll('_', ' ')}</small>
                        {isSelected && <span className="medallion-selected-pill">SELECTED</span>}
                      </button>
                    </foreignObject>
                  )
                })}
              </svg>
            </div>
          </section>
        )}

        <nav className="agents-map" aria-label="Workforce sections">
          <a href="#runtime-identities" onClick={e => { e.preventDefault(); jumpToSection('runtime-identities') }}><strong>Runtime identities</strong><span>Durable registry used by Planning and the office. {runtime.identities.length} loaded.</span></a>
          <a href="#workforce-catalog" onClick={e => { e.preventDefault(); jumpToSection('workforce-catalog') }}><strong>Imported catalog</strong><span>Specialist and skill definitions. Not registered identities.</span></a>
          <a href="#demonstration-agents" onClick={e => { e.preventDefault(); jumpToSection('demonstration-agents') }}><strong>Demonstration agents</strong><span>Simulator roles and workload. Not runtime identities.</span></a>
        </nav>
        {loading && !agents.length && <p role="status">Loading the workforce snapshot…</p>}
        {error && !formError && <p className="callout danger" role="alert">{error} Demonstration cards below may be missing or stale.</p>}

        <section id="runtime-identities" className="agents-anchor" aria-labelledby="runtime-identities-title">
          <p className="agents-kind agents-kind-runtime">Real registry</p>
          <h2 id="runtime-identities-title">Runtime identities</h2>
          <p className="agents-section-note">These are the identities Planning and the office can use. Registration leaves an identity provisioned. It does not grant tools, permissions, or a task.</p>
          <IdentityWorkforce />
        </section>

        <section id="workforce-catalog" className="agents-anchor" aria-labelledby="workforce-catalog-title">
          <p className="agents-kind agents-kind-catalog">Imported definitions</p>
          <h2 id="workforce-catalog-title">Catalog boundary</h2>
          <p className="agents-section-note">The catalog stores imported specialist and skill definitions. Browsing it does not create a runtime identity. Approval and activation stay on the existing catalog controls and still follow their review rules.</p>
          <AgentCatalog />
        </section>

        <section id="demonstration-agents" aria-labelledby="demonstration-agents-title">
          <div className="page-title">
            <div>
              <p className="agents-kind agents-kind-demo">Simulator only</p>
              <p className="eyebrow">Five permanent operators</p>
              <h2 id="demonstration-agents-title">Demonstration agents</h2>
              <p>Seeded simulation roles and workload. These cards describe the demonstration. They are not the runtime identities registered above.</p>
            </div>
            <button className="secondary" type="button" aria-expanded={showForm} aria-controls="demo-create" disabled={busy} onClick={() => { setShowForm(value => !value); setFormError('') }}>
              {showForm ? 'Hide temporary agent form' : 'Create temporary agent'}
            </button>
          </div>
          {message && <p className="callout success" role="status">{message}</p>}
          {showForm && <form ref={formRef} id="demo-create" className="panel create-form demo-form" onSubmit={event => void create(event)} aria-label="Create demonstration agent">
            <p>This adds a restricted simulation agent to the demonstration. It does not register a runtime identity, and it cannot be selected for planning.</p>
            <label>Name<input name="name" required minLength={2} maxLength={60} disabled={busy} /></label>
            <label>Role<input name="role" required minLength={2} maxLength={100} disabled={busy} /></label>
            <label>Department<select name="department" required disabled={busy || departments.length === 0}>{departments.map(department => <option value={department.id} key={department.id}>{department.name}</option>)}</select></label>
            {!departments.length && <p role="status">No demonstration departments are loaded, so a temporary agent cannot be placed.</p>}
            <button className="primary" disabled={busy || departments.length === 0}>{busy ? 'Creating…' : 'Create restricted simulation'}</button>
            {formError && <p role="alert">{formError}</p>}
          </form>}
          <div className="filters demo-toolbar">
            <label>Find a demonstration agent<input value={query} onChange={event => setQuery(event.target.value)} placeholder="Name, role, or description" autoComplete="off" /></label>
            <label>Recorded status<select aria-label="Demonstration status" value={status} onChange={event => setStatus(event.target.value)}><option value="">All statuses</option>{statuses.map(item => <option key={item} value={item}>{item.replaceAll('_', ' ')}</option>)}</select></label>
            <label>Department<select aria-label="Demonstration department" value={departmentId} onChange={event => setDepartmentId(event.target.value)}><option value="">All departments</option>{departmentId && !departments.some(department => department.id === departmentId) && <option value={departmentId}>Selected department (not in snapshot)</option>}{departments.map(department => <option key={department.id} value={department.id}>{department.name}</option>)}</select></label>
            <label>Record<select aria-label="Demonstration record" value={kind} onChange={event => setKind(event.target.value as DemonstrationKind)}><option value="">Permanent and temporary</option><option value="permanent">Permanent demonstration</option><option value="temporary">Temporary demonstration</option></select></label>
          </div>
          <p className="demo-meta" aria-live="polite">
            <span>Showing {visible.length} of {agents.length} demonstration agents</span>
            {filtersActive && <button type="button" className="secondary" onClick={() => { setQuery(''); setStatus(''); setDepartmentId(''); setKind('') }}>Clear demonstration filters</button>}
          </p>
          {!loading && !agents.length && <p>No demonstration agents are in this snapshot.</p>}
          {agents.length > 0 && !visible.length && <p>No demonstration agents match this filter.</p>}
          <div className="agent-grid demo-list">{visible.map(agent => {
            const department = departments.find(item => item.id === agent.departmentId)?.name ?? 'Unknown department'
            const task = tasks.find(item => item.id === agent.currentTaskId)
            const reliabilityPct = Math.round((agent.performance?.reliabilityScore ?? 0) * 100)
            const visual = agentVisual(agent.id)
            const cardStyle = { borderTop: `2px solid ${visual.border}` } as CSSProperties
            return <article className="agent-card demo-card" key={agent.id} style={cardStyle} aria-label={`${agent.name} demonstration`}>
              <button className="card-hit" type="button" onClick={() => selectAgent(agent.id)} aria-label={`Open ${agent.name}`} />
              <div className="agent-heading">
                <AgentAvatar id={agent.id} name={agent.name} size="lg" active={!['idle', 'offline', 'completed', 'failed'].includes(agent.status)} />
                <div>
                  <h2>{agent.name}</h2>
                  <p style={{ color: visual.color, fontSize: '0.79rem' }}>{agent.role} · {visual.roleTag}</p>
                </div>
                <ReliabilityRing pct={reliabilityPct} color={visual.color} />
                <Status value={agent.status} />
              </div>
              <p className="muted" style={{ margin: 0, fontSize: '0.78rem' }}>{department} · {agent.isTemporary ? 'Temporary' : 'Permanent'} demonstration · not a runtime identity</p>
              {agent.description && <p style={{ margin: 0 }}>{agent.description}</p>}
              <div className="agent-capability-chips">
                {agent.capabilities.length
                  ? agent.capabilities.map(cap => <span key={cap}>{cap}</span>)
                  : <span>No capabilities recorded</span>}
              </div>
              <Progress value={agent.progress} label="Simulated progress" />
              <div className="agent-card-bottom"><span>{task?.title ?? 'Standing by (no active assignment)'}</span><strong>Simulated reliability {reliabilityPct}%</strong></div>
            </article>
          })}</div>
        </section>
      </div>

      {focusedAgent && focusedVisual && (
        <motion.aside
          key={focusedAgent.id}
          initial={{ opacity: 0.72, y: 6 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.16, ease: 'easeOut' }}
          className="agents-inspector-panel"
          aria-label="Selected Operator Profile"
        >
          <div className="inspector-head-label">
            <span>Selected Operator Profile</span>
            <span className="inspector-role-code" style={{ color: focusedVisual.color }}>{focusedVisual.roleTag}</span>
          </div>

          <div className="inspector-identity">
            <div
              className="inspector-avatar-halo"
              style={{ '--medallion-glow': focusedVisual.glow, '--medallion-color': focusedVisual.color } as CSSProperties}
            >
              <AgentAvatar
                id={focusedAgent.id}
                name={focusedAgent.name}
                size="lg"
                active={stateTone(focusedAgent.status) === 'active'}
              />
            </div>
            <div className="inspector-identity-copy">
              <strong className="inspector-name">{focusedAgent.name}</strong>
              <p>{focusedAgent.role}</p>
              <div className="inspector-badges">
                <span className="inspector-dept-pill">{focusedDept}</span>
                <Status value={focusedAgent.status} />
              </div>
            </div>
          </div>

          <div className="inspector-execution-box">
            <div className="inspector-execution-head">
              <span>Current Execution</span>
              <strong>{Math.round(focusedAgent.progress)}%</strong>
            </div>
            {focusedTask ? (
              <button type="button" className="inspector-task-link" onClick={() => selectTask?.(focusedTask.id)}>
                <span>{focusedTask.title}</span>
                <NavIcon name="next" />
              </button>
            ) : (
              <p>{focusedAgent.statusMessage ?? 'Standing by (no active assignment)'}</p>
            )}
            <div className="inspector-progress-track" aria-hidden="true">
              <span
                style={{
                  width: `${Math.max(focusedAgent.progress > 0 ? 6 : 0, Math.min(100, focusedAgent.progress))}%`,
                  background: `linear-gradient(90deg, ${focusedVisual.color}, #a78bfa)`,
                }}
              />
            </div>
          </div>

          <div className="inspector-rings-row">
            <MetricDonut pct={focusedRelPct} label="Reliability" fromColor="#34d399" toColor="#8b5cf6" />
            <MetricDonut pct={focusedCompPct} label="Completion" fromColor={focusedVisual.color} toColor="#38bdf8" />
          </div>

          {focusedProjects.length > 0 && (
            <div className="inspector-caps">
              <span>Associated Projects</span>
              <div className="inspector-project-links">
                {focusedProjects.map(pid => (
                  <Link key={pid} to={`/projects?id=${encodeURIComponent(pid)}`} className="inspector-project-pill">
                    <i style={{ background: projectVisual(pid).color }} aria-hidden="true" />
                    <span>{pid}</span>
                  </Link>
                ))}
              </div>
            </div>
          )}

          {focusedTasks.length > 0 && (
            <div className="inspector-caps">
              <span>Assigned Tasks ({focusedTasks.length})</span>
              <div className="inspector-assigned-list">
                {focusedTasks.slice(0, 3).map(t => (
                  <button key={t.id} type="button" className="inspector-assigned-item" onClick={() => selectTask?.(t.id)}>
                    <span>{t.title}</span>
                    <small>{t.status.replaceAll('_', ' ')}</small>
                  </button>
                ))}
              </div>
            </div>
          )}

          <div className="inspector-caps">
            <span>Capabilities</span>
            <div className="agent-capability-chips">
              {focusedAgent.capabilities.length
                ? focusedAgent.capabilities.slice(0, 5).map(cap => <span key={cap}>{cap}</span>)
                : <span>Standard operator scope</span>}
            </div>
          </div>

          <div className="inspector-footer-actions">
            <button type="button" className="secondary" onClick={() => selectAgent(focusedAgent.id)}>
              Open full operator profile →
            </button>
            <div className="inspector-cross-row">
              <Link to={`/tasks?agent=${encodeURIComponent(`agent:${focusedAgent.id}`)}`} className="inspector-cross-link">
                Tasks ({focusedTasks.length}) →
              </Link>
              <Link to={`/audit?actor=${encodeURIComponent(`actor:${focusedAgent.id}`)}`} className="inspector-cross-link">
                Activity ({focusedEventCount}) →
              </Link>
              <button
                type="button"
                className="inspector-cross-link"
                onClick={() => window.dispatchEvent(new CustomEvent('jarvis:ask', { detail: { prompt: `Status of ${focusedAgent.name}`, contextLabel: `Agent · ${focusedAgent.name}` } }))}
              >
                <NavIcon name="sparkles" />Ask Jarvis
              </button>
            </div>
            <details className="inspector-governance-details">
              <summary>Runtime governance &amp; catalog</summary>
              <div className="inspector-governance-body">
                <span>{runtime.identities.length} durable runtime identities · {totalCount} simulator roles</span>
                <div className="inspector-governance-links">
                  <a href="#runtime-identities" onClick={e => { e.preventDefault(); jumpToSection('runtime-identities') }}>Runtime registry</a>
                  <a href="#workforce-catalog" onClick={e => { e.preventDefault(); jumpToSection('workforce-catalog') }}>Catalog</a>
                  <a href="#demonstration-agents" onClick={e => { e.preventDefault(); jumpToSection('demonstration-agents') }}>Full roster</a>
                </div>
              </div>
            </details>
          </div>
        </motion.aside>
      )}
    </div>
  </div>
}
