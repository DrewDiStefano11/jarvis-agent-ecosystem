import { useState } from 'react'
import { Link } from 'react-router-dom'
import { Status } from '../components/Status'
import { useAppStore } from '../state/AppStore'
import '../styles/evolution.css'

type FilterKind = 'all' | 'completed' | 'active' | 'proposed' | 'limitations'

interface EvolutionItem {
  id: string
  kind: 'completed' | 'active' | 'proposed' | 'limitation'
  title: string
  detail: string
  evidence: string
  taskId?: string
}

const capabilityTracks = [
  { name: 'Conversational AI OS Workspace', pct: 88, detail: 'ChatGPT/Claude-style Home, multi-ring Intelligence Orb, streaming/steering UX' },
  { name: 'Linear-Style Projects Studio', pct: 86, detail: 'Directory rail, completion ring, Board/List views, roadmap progress strip' },
  { name: 'Workforce Coordination & Topology', pct: 82, detail: 'Hierarchy graph, utilization charts, boundary isolation between runtime & demo' },
  { name: 'Infrastructure & Outbox Recovery', pct: 92, detail: 'Replay-safe event outbox, lease fencing, topology & resource gauges' },
  { name: 'Knowledge Graph Visualization', pct: 64, detail: 'Obsidian graph/hierarchy/timeline ready; vector/embedding backend deferred' },
  { name: 'Zero-Cost Provider Routing', pct: 78, detail: 'Strict $0.00 ceiling, DPAPI key encryption, personal free-tier acceptance' },
]

const proposedRoadmap: EvolutionItem[] = [
  {
    id: 'prop-sched',
    kind: 'proposed',
    title: 'Natural-language recurring schedules & standing scope grants',
    detail: 'Proposed next milestone: wire cron expression persistence cleanly to native worker leases with revocable per-project caps.',
    evidence: 'Proposed objective · Not yet implemented',
  },
  {
    id: 'prop-memory',
    kind: 'proposed',
    title: 'Dedicated open-source local memory engine integration',
    detail: 'Connect semantic retrieval and consolidation cleanly behind the Memory graph provenance interface in a future campaign.',
    evidence: 'Deferred to future memory campaign',
  },
  {
    id: 'prop-host',
    kind: 'proposed',
    title: 'Permanent host activation & Hyper-V containment verification',
    detail: 'Separate infrastructure campaign for physical host onboarding and production credential enrollment.',
    evidence: 'Out of current remote showcase scope',
  },
]

const knownLimitations: EvolutionItem[] = [
  {
    id: 'lim-voice',
    kind: 'limitation',
    title: 'Realtime voice interface intentionally excluded',
    detail: 'Conversation contracts preserve text-first modularity so future speech pipelines can attach without rewriting state.',
    evidence: 'Scope boundary',
  },
  {
    id: 'lim-preview',
    kind: 'limitation',
    title: 'Remote showcase preview uses read-only fixtures',
    detail: 'Preview deployment displays isolated demonstration telemetry and disables mutating actions cleanly.',
    evidence: 'Safety boundary',
  },
  {
    id: 'lim-billing',
    kind: 'limitation',
    title: 'Zero paid cloud inference allowed ($0.00 cap)',
    detail: 'Paid billing endpoints remain strictly blocked; only free-tier personal quotas or local host runtime are permitted.',
    evidence: 'Policy guardrail',
  },
]

export function Evolution() {
  const { tasks, system, selectTask } = useAppStore()
  const [filter, setFilter] = useState<FilterKind>('all')

  const platformTasks = tasks.filter(t => t.projectId === 'jarvis-platform')
  const confirmedItems: EvolutionItem[] = platformTasks.map(task => ({
    id: `task-${task.id}`,
    kind: task.status === 'completed' ? 'completed' : 'active',
    title: task.title,
    detail: task.result ?? task.description,
    evidence: `Confirmed task · ${task.status.replaceAll('_', ' ')} (${task.progress}%)`,
    taskId: task.id,
  }))

  const allItems = [...confirmedItems, ...proposedRoadmap, ...knownLimitations]
  const visible = allItems.filter(item => {
    if (filter === 'all') return true
    if (filter === 'limitations') return item.kind === 'limitation'
    return item.kind === filter
  })

  const completedCount = confirmedItems.filter(i => i.kind === 'completed').length
  const activeCount = confirmedItems.filter(i => i.kind === 'active').length

  return (
    <div className="evolution-page">
      <header className="page-title">
        <div>
          <p className="eyebrow">System development &amp; capability growth</p>
          <h1>Evolution</h1>
          <p>Tracks Jarvis platform engineering milestones, capability maturity, and explicit boundary limitations.</p>
        </div>
        <Link to="/projects?id=jarvis-platform" className="secondary">Open Platform Project →</Link>
      </header>

      <section className="evo-scorecard" aria-label="Evolution summary">
        <div className="evo-stat">
          <span>Confirmed Completed</span>
          <strong>{completedCount}</strong>
          <small>Verified jarvis-platform milestones</small>
        </div>
        <div className="evo-stat">
          <span>Active Development</span>
          <strong>{activeCount}</strong>
          <small>In progress or queued on PR #199</small>
        </div>
        <div className="evo-stat">
          <span>Baseline Integration</span>
          <strong>PR #198</strong>
          <small>11 main CI checks green before branch</small>
        </div>
        <div className="evo-stat">
          <span>Cost Policy Boundary</span>
          <strong>$0.00</strong>
          <small>{system?.environment ?? 'local'} · zero-cost enforced</small>
        </div>
      </section>

      <section className="evo-caps-panel" aria-label="Capability maturity matrix">
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', flexWrap: 'wrap', gap: 10 }}>
          <div>
            <h2 style={{ margin: 0, fontSize: '1rem' }}>Capability Growth Matrix</h2>
            <p className="muted" style={{ margin: '3px 0 0', fontSize: '0.8rem' }}>Relative completeness across Jarvis OS subsystems</p>
          </div>
          <span className="status status-completed">PR #199 Draft Active</span>
        </div>
        <div className="evo-caps-grid">
          {capabilityTracks.map(track => (
            <div className="evo-cap-card" key={track.name}>
              <div className="evo-cap-head">
                <strong>{track.name}</strong>
                <span>{track.pct}%</span>
              </div>
              <div className="evo-cap-track" aria-hidden="true">
                <div className="evo-cap-fill" style={{ width: `${track.pct}%` }} />
              </div>
              <small>{track.detail}</small>
            </div>
          ))}
        </div>
      </section>

      <div className="evo-split">
        <section className="evo-caps-panel" aria-label="System evolution timeline">
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 10 }}>
            <h2 style={{ margin: 0, fontSize: '1rem' }}>Development Timeline &amp; Roadmap</h2>
            <div className="evo-tabs" role="group" aria-label="Filter evolution records">
              {(['all', 'completed', 'active', 'proposed', 'limitations'] as FilterKind[]).map(kind => (
                <button key={kind} type="button" aria-pressed={filter === kind} onClick={() => setFilter(kind)}>
                  {kind === 'all' ? 'All' : kind === 'limitations' ? 'Limitations' : kind[0]!.toUpperCase() + kind.slice(1)}
                </button>
              ))}
            </div>
          </div>

          <div className="evo-timeline">
            {visible.map(item => (
              <article className={`evo-entry kind-${item.kind}`} key={item.id}>
                <div className="evo-entry-head">
                  <strong>{item.title}</strong>
                  <Status value={item.kind === 'completed' ? 'completed' : item.kind === 'active' ? 'in_progress' : item.kind === 'limitation' ? 'paused' : 'queued'} />
                </div>
                <p>{item.detail}</p>
                <div className="evo-entry-foot">
                  <span>{item.evidence}</span>
                  {item.taskId && (
                    <button type="button" className="link-button" onClick={() => selectTask(item.taskId!)}>
                      Inspect task →
                    </button>
                  )}
                </div>
              </article>
            ))}
          </div>
        </section>

        <div className="evo-side-stack">
          <section className="evo-caps-panel" aria-label="Known system limitations">
            <h2 style={{ margin: 0, fontSize: '1rem' }}>Known Boundaries &amp; Exclusions</h2>
            <div className="evo-limit-list">
              {knownLimitations.map(limit => (
                <div className="evo-limit-item" key={limit.id}>
                  <strong>{limit.title}</strong>
                  <small>{limit.detail}</small>
                </div>
              ))}
            </div>
          </section>
        </div>
      </div>
    </div>
  )
}
