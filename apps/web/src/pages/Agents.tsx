import { useEffect, useMemo, useRef, useState, type CSSProperties, type FormEvent } from 'react'
import { AgentAvatar, agentVisual } from '../components/AgentAvatar'
import { useAppStore } from '../state/AppStore'
import { Progress, Status } from '../components/Status'
import { IdentityWorkforce } from '../components/IdentityWorkforce'
import { AgentCatalog } from '../components/AgentCatalog'
import type { Agent } from '../types/contracts'
import { demonstrationStatuses, filterDemonstrationAgents, type DemonstrationKind } from './agents/demonstration'
import '../styles/agents-workspace.css'

type MetricMode = 'reliability' | 'completion' | 'workload'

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
  const { agents, departments, tasks, action, selectAgent, loading, error, runtime } = useAppStore()
  const [showForm, setShowForm] = useState(false)
  const [busy, setBusy] = useState(false)
  const [formError, setFormError] = useState('')
  const [message, setMessage] = useState('')
  const [query, setQuery] = useState('')
  const [status, setStatus] = useState('')
  const [departmentId, setDepartmentId] = useState('')
  const [kind, setKind] = useState<DemonstrationKind>('')
  const [metricTab, setMetricTab] = useState<MetricMode>('reliability')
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

  // Position hierarchy up to 3 tiers on 860x340 canvas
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
      const step = 820 / Math.max(list.length, 1)
      list.forEach((item, idx) => {
        pos.set(item.id, { x: Math.round(step * idx + step / 2 + 20), y, isRoot })
      })
    }
    placeRow(roots, 44, true)
    placeRow(mid, leaves.length ? 168 : 225)
    placeRow(leaves, 290)
    return pos
  }, [agents])

  const rankedMetrics = useMemo(() => {
    return [...agents]
      .map(agent => {
        const value = metricTab === 'reliability'
          ? Math.round((agent.performance?.reliabilityScore ?? 0) * 100)
          : metricTab === 'completion'
            ? Math.round((agent.performance?.completionRate ?? 0) * 100)
            : Math.min(100, (agent.currentTaskId ? 45 : 0) + agent.queuedTaskIds.length * 22 + Math.round(agent.progress * 0.35))
        return { agent, value }
      })
      .sort((a, b) => b.value - a.value)
      .slice(0, 7)
  }, [agents, metricTab])

  return <div className="agents-page">
    <header className="page-title">
      <div>
        <p className="eyebrow">Local workforce command center</p>
        <h1>Agents</h1>
        <p>Runtime identities, imported catalog definitions, and demonstration operators are separated cleanly by authorization boundary.</p>
      </div>
    </header>

    <section className="agents-kpi-ribbon" aria-label="Workforce metrics">
      <div className="agents-kpi-card">
        <div className="agents-kpi-top"><strong>{totalCount}</strong></div>
        <span>Demonstration Operators</span>
        <small>{departments.length} departments · {runtime.identities.length} runtime identities</small>
      </div>
      <div className="agents-kpi-card kpi-active">
        <div className="agents-kpi-top">
          <strong>{activeAgentsCount}</strong>
          {activeAgentsCount > 0 && <span className="agents-live-dot" aria-hidden="true" />}
        </div>
        <span>Active Coordination</span>
        <small>Planning, researching, or executing</small>
      </div>
      <div className="agents-kpi-card kpi-reliability">
        <div className="agents-kpi-top"><strong>{meanReliability}%</strong></div>
        <span>Simulated Reliability</span>
        <small>Mean benchmark across roster</small>
      </div>
      <div className="agents-kpi-card kpi-attention">
        <div className="agents-kpi-top"><strong>{blockedOrWaitingCount}</strong></div>
        <span>Awaiting / Attention</span>
        <small>{blockedOrWaitingCount ? 'Requires gate or review' : 'All queues healthy'}</small>
      </div>
    </section>

    {agents.length > 0 && (
      <section className="agents-command-grid" aria-label="Workforce visualization">
        <div className="agents-topology-panel">
          <div className="agents-panel-head">
            <div>
              <h2>Workforce Hierarchy &amp; Coordination Graph</h2>
              <p>Reporting hierarchy and active task delegation topology. Click any operator to inspect details.</p>
            </div>
          </div>
          <div className="agents-topology-canvas">
            <svg viewBox="0 0 860 340" role="img" aria-label="Workforce hierarchy topology graph">
              <defs>
                <linearGradient id="agentsTopoGrad" x1="0%" y1="0%" x2="100%" y2="100%">
                  <stop offset="0%" stopColor="#a78bfa" />
                  <stop offset="100%" stopColor="#34d399" />
                </linearGradient>
              </defs>
              {agents.map(agent => {
                if (!agent.managerId) return null
                const from = layoutNodes.get(agent.managerId)
                const to = layoutNodes.get(agent.id)
                if (!from || !to) return null
                const midY = Math.round((from.y + to.y) / 2)
                const pathD = `M ${from.x} ${from.y + 22} C ${from.x} ${midY}, ${to.x} ${midY}, ${to.x} ${to.y - 24}`
                const active = hoveredAgentId === agent.id || hoveredAgentId === agent.managerId
                return (
                  <path
                    key={`${agent.managerId}-${agent.id}`}
                    d={pathD}
                    className={`topology-flow-line${active ? ' is-active' : ''}`}
                  />
                )
              })}
              {agents.map(agent => {
                const pt = layoutNodes.get(agent.id)
                if (!pt) return null
                const tone = stateTone(agent.status)
                const w = pt.isRoot ? 168 : 148
                const h = 46
                return (
                  <foreignObject
                    key={agent.id}
                    x={Math.max(4, Math.min(860 - w - 4, pt.x - w / 2))}
                    y={Math.max(4, Math.min(340 - h - 4, pt.y - h / 2))}
                    width={w}
                    height={h}
                    className="topology-node-fo"
                  >
                    <button
                      type="button"
                      className={`topology-node-btn${pt.isRoot ? ' is-root' : ''}`}
                      onMouseEnter={() => setHoveredAgentId(agent.id)}
                      onMouseLeave={() => setHoveredAgentId(null)}
                      onClick={() => selectAgent(agent.id)}
                    >
                      <AgentAvatar id={agent.id} name={agent.name} size="sm" active={tone === 'active'} />
                      <span className="topology-node-text">
                        <strong>{agent.name}</strong>
                        <small>{agent.role}</small>
                      </span>
                      <span className={`topology-status-dot state-${tone}`} aria-hidden="true" />
                    </button>
                  </foreignObject>
                )
              })}
            </svg>
          </div>
        </div>

        <div className="agents-perf-panel">
          <div className="agents-panel-head">
            <div>
              <h2>Performance &amp; Utilization</h2>
              <p>Simulated benchmark and loaded queue score</p>
            </div>
            <div className="agents-perf-tabs" role="group" aria-label="Agent metric selector">
              <button type="button" aria-pressed={metricTab === 'reliability'} onClick={() => setMetricTab('reliability')}>Reliability</button>
              <button type="button" aria-pressed={metricTab === 'completion'} onClick={() => setMetricTab('completion')}>Completion</button>
              <button type="button" aria-pressed={metricTab === 'workload'} onClick={() => setMetricTab('workload')}>Workload</button>
            </div>
          </div>
          <div className="agents-bar-list">
            {rankedMetrics.map(({ agent, value }) => {
              const v = agentVisual(agent.id)
              return (
                <button
                  key={agent.id}
                  type="button"
                  className="agents-bar-row"
                  onClick={() => selectAgent(agent.id)}
                >
                  <div className="agents-bar-meta">
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                      <AgentAvatar id={agent.id} name={agent.name} size="xs" active={agent.status !== 'idle'} />
                      <strong>{agent.name}</strong>
                      <span>{agent.status.replaceAll('_', ' ')}</span>
                    </div>
                    <strong>{value}%</strong>
                  </div>
                  <div className="agents-bar-track" aria-hidden="true">
                    <div className="agents-bar-fill" style={{ width: `${value}%`, background: `linear-gradient(90deg, #7c3aed, ${v.color})` }} />
                  </div>
                </button>
              )
            })}
          </div>
        </div>
      </section>
    )}

    <nav className="agents-map" aria-label="Workforce sections">
      <a href="#runtime-identities"><strong>Runtime identities</strong><span>Durable registry used by Planning and the office. {runtime.identities.length} loaded.</span></a>
      <a href="#workforce-catalog"><strong>Imported catalog</strong><span>Specialist and skill definitions. Not registered identities.</span></a>
      <a href="#demonstration-agents"><strong>Demonstration agents</strong><span>Simulator roles and workload. Not runtime identities.</span></a>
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
}
