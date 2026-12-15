import { useId, type CSSProperties } from 'react'
import { Link } from 'react-router-dom'
import { projectTitle, projectVisual } from '../state/projectVisual'
import type { HomeMotionLevel } from '../state/homePreferences'
import type { Agent, Approval, Task } from '../types/contracts'
import { AgentConstruct } from './AgentConstruct'
import { agentVisual } from './AgentAvatar'
import { type IntelligenceState } from './IntelligenceCore'
import { NavIcon } from './NavIcon'
import { Status } from './Status'

interface HomeEcosystemFieldProps {
  agents: Agent[]
  tasks: Task[]
  approvals: Approval[]
  coreState: IntelligenceState
  motionLevel: HomeMotionLevel
  demoPulse?: boolean
  immersive?: boolean
  selectedAgentId: string | null
  onSelectAgentSpotlight: (id: string | null) => void
  onAskAboutAgent: (agent: Agent) => void
  onInspectTask: (taskId: string) => void
  onOpenAgentProfile: (agentId: string) => void
}

const PRIORITY_IDS = ['atlas', 'forge', 'scout', 'venture', 'sentinel']
const ACTIVE_STATUSES = new Set(['in_progress', 'planning', 'assigned', 'retrying'])

const SLOTS = [
  { side: 'left', svgX: 120, svgY: 170, style: { left: '7.2%', top: '27%' } as CSSProperties },
  { side: 'left', svgX: 135, svgY: 442, style: { left: '8.4%', top: '67%' } as CSSProperties },
  { side: 'right', svgX: 1080, svgY: 150, style: { left: '92.8%', top: '24%' } as CSSProperties },
  { side: 'right', svgX: 1087, svgY: 340, style: { left: '93.4%', top: '52%' } as CSSProperties },
  { side: 'right', svgX: 1068, svgY: 517, style: { left: '91.8%', top: '78%' } as CSSProperties },
]

function selectFeaturedSpecialists(agents: Agent[], tasks: Task[]): Agent[] {
  const activeAgentIds = new Set(
    tasks.filter(t => ACTIVE_STATUSES.has(t.status)).flatMap(t => t.assignedAgentIds ?? []),
  )
  const pool = agents.filter(a => a.id !== 'jarvis')
  const scored = pool.map(agent => {
    const prioIdx = PRIORITY_IDS.indexOf(agent.id)
    const activeBonus = activeAgentIds.has(agent.id) ? 100 : 0
    const prioBonus = prioIdx >= 0 ? 40 - prioIdx * 4 : 0
    const statusBonus = agent.status !== 'idle' && agent.status !== 'offline' ? 20 : 0
    return { agent, score: activeBonus + prioBonus + statusBonus }
  })
  scored.sort((a, b) => b.score - a.score)
  return scored.slice(0, 5).map(item => item.agent)
}

export function HomeEcosystemField({
  agents,
  tasks,
  approvals,
  coreState,
  motionLevel,
  demoPulse,
  immersive = false,
  selectedAgentId,
  onSelectAgentSpotlight,
  onAskAboutAgent,
  onInspectTask,
  onOpenAgentProfile,
}: HomeEcosystemFieldProps) {
  const uid = useId().replace(/[^a-zA-Z0-9_-]/g, '')
  const isShowcase = Boolean(import.meta.env?.VITE_SHOWCASE)
  const featured = selectFeaturedSpecialists(agents, tasks)

  if (!featured.length) return null

  const coreCenter = immersive ? { x: 600, y: 215 } : { x: 600, y: 185 }
  const leftPort = { x: coreCenter.x - 66, y: coreCenter.y }
  const rightPort = { x: coreCenter.x + 66, y: coreCenter.y }

  const agentNodes = featured.map((agent, idx) => {
    const slot = SLOTS[idx]!
    const visual = agentVisual(agent.id || agent.name)
    const agentTasks = tasks.filter(
      t => t.assignedAgentIds.includes(agent.id) || t.assignedManagerId === agent.id || agent.queuedTaskIds.includes(t.id),
    )
    const currentTask = agentTasks.find(t => t.id === agent.currentTaskId)
      ?? agentTasks.find(t => ACTIVE_STATUSES.has(t.status))
      ?? agentTasks[0]
    const isWorking = Boolean(
      agentTasks.some(t => ACTIVE_STATUSES.has(t.status))
      || !['idle', 'offline', 'completed', 'paused'].includes(agent.status),
    )
    const pendingGate = approvals.some(a => a.status === 'pending' && a.requestedByAgentId === agent.id)
    const port = slot.side === 'left' ? leftPort : rightPort
    const midX = Math.round((slot.svgX + port.x) / 2)
    const pathD = `M ${slot.svgX} ${slot.svgY} C ${midX} ${slot.svgY}, ${midX} ${port.y}, ${port.x} ${port.y}`
    return {
      agent,
      slot,
      visual,
      agentTasks,
      currentTask,
      isWorking,
      pendingGate,
      port,
      pathD,
    }
  })

  const spotlight = selectedAgentId ? agentNodes.find(n => n.agent.id === selectedAgentId) ?? null : null
  const spotlightProjects = spotlight
    ? [...new Set(spotlight.agentTasks.map(t => t.projectId).filter((id): id is string => Boolean(id)))].slice(0, 3)
    : []

  const allowPacketMotion = motionLevel !== 'minimal' && (!isShowcase || Boolean(demoPulse) || coreState === 'thinking' || coreState === 'listening')

  return (
    <div
      className={`home-ecosystem-field${immersive ? ' is-immersive' : ''}`}
      data-motion={motionLevel}
      aria-label="Live Jarvis ecosystem agents"
    >
      {/* Neural Conduit & Ambient Field SVG Layer */}
      <svg className="eco-conduit-svg" viewBox="0 0 1200 680" preserveAspectRatio="none" aria-hidden="true">
        <defs>
          <radialGradient id={`${uid}-ambient`} cx="50%" cy="32%" r="54%">
            <stop offset="0%" stopColor="#38bdf8" stopOpacity="0.14" />
            <stop offset="52%" stopColor="#0284c7" stopOpacity="0.05" />
            <stop offset="100%" stopColor="#040710" stopOpacity="0" />
          </radialGradient>
        </defs>

        <rect width="1200" height="680" fill={`url(#${uid}-ambient)`} />

        {/* Subtle ambient spatial calibration ring */}
        <circle
          cx={coreCenter.x}
          cy={coreCenter.y}
          r={immersive ? 235 : 195}
          fill="none"
          stroke="rgba(56, 189, 248, 0.08)"
          strokeWidth="1"
          strokeDasharray="4 10"
        />

        {/* Core terminal ports */}
        <circle cx={leftPort.x} cy={leftPort.y} r="3.5" fill="#67e8f9" fillOpacity="0.82" />
        <circle cx={rightPort.x} cy={rightPort.y} r="3.5" fill="#67e8f9" fillOpacity="0.82" />

        {agentNodes.map((node, idx) => {
          const isHot = spotlight?.agent.id === node.agent.id || node.isWorking
          const strokeColor = node.pendingGate ? '#fbbf24' : node.visual.color
          const strokeOpacity = spotlight?.agent.id === node.agent.id ? 0.88 : node.isWorking ? 0.56 : 0.22
          return (
            <g key={node.agent.id}>
              <path
                d={node.pathD}
                fill="none"
                stroke={strokeColor}
                strokeWidth={isHot ? 1.75 : 1.1}
                strokeOpacity={strokeOpacity}
                strokeDasharray={node.isWorking || spotlight?.agent.id === node.agent.id ? undefined : '4 5'}
                className="eco-conduit-path"
              />
              <circle
                cx={node.slot.svgX}
                cy={node.slot.svgY}
                r="3"
                fill={strokeColor}
                fillOpacity={isHot ? 0.9 : 0.4}
              />
              {allowPacketMotion && (node.isWorking || spotlight?.agent.id === node.agent.id) && (
                <circle r="3" fill={strokeColor} className="eco-conduit-packet">
                  <animateMotion
                    dur={motionLevel === 'high' ? `${2.2 + idx * 0.28}s` : '4.2s'}
                    repeatCount="indefinite"
                    path={node.pathD}
                  />
                </circle>
              )}
            </g>
          )
        })}
      </svg>

      {/* Interactive Autonomous Specialist Constructs */}
      {agentNodes.map((node, idx) => {
        const isSelected = spotlight?.agent.id === node.agent.id
        const statusShort = node.currentTask && ACTIVE_STATUSES.has(node.currentTask.status)
          ? `${Math.round(node.currentTask.progress ?? 0)}%`
          : node.pendingGate
            ? 'Gate'
            : 'Standby'

        return (
          <button
            key={node.agent.id}
            type="button"
            className={`eco-agent-node${isSelected ? ' is-selected' : ''}${node.isWorking ? ' is-working' : ''}`}
            style={{
              ...node.slot.style,
              ['--eco-float-delay' as string]: `${idx * 0.55}s`,
              ['--eco-accent' as string]: node.visual.color,
            }}
            aria-pressed={isSelected}
            aria-label={`Inspect ${node.agent.name} construct (${node.agent.role})`}
            onClick={() => onSelectAgentSpotlight(isSelected ? null : node.agent.id)}
          >
            <AgentConstruct
              agentId={node.agent.id}
              name={node.agent.name}
              roleTag={node.visual.roleTag}
              color={node.visual.color}
              status={node.agent.status}
              active={node.isWorking}
              selected={isSelected}
              compact={!immersive}
            />
            <span className="eco-agent-label">
              <strong>{node.agent.name}</strong>
              <small>
                <i style={{ background: node.isWorking ? '#34d399' : node.pendingGate ? '#fbbf24' : node.visual.color }} aria-hidden="true" />
                {node.visual.roleTag} · {statusShort}
              </small>
            </span>
          </button>
        )
      })}

      {/* Anchored Contextual Agent Spotlight Card */}
      {spotlight && (
        <section
          className={`eco-agent-spotlight${spotlight.slot.side === 'right' ? ' is-side-right' : ''}`}
          role="region"
          aria-label={`${spotlight.agent.name} ecosystem spotlight`}
        >
          <div className="eco-spotlight-head">
            <AgentConstruct
              agentId={spotlight.agent.id}
              name={spotlight.agent.name}
              roleTag={spotlight.visual.roleTag}
              color={spotlight.visual.color}
              status={spotlight.agent.status}
              active={spotlight.isWorking}
              selected
              compact
            />
            <div className="eco-spotlight-identity">
              <div className="eco-spotlight-title-row">
                <strong>{spotlight.agent.name}</strong>
                <Status value={spotlight.agent.status} />
              </div>
              <small>{spotlight.agent.role}</small>
            </div>
            <button
              type="button"
              className="ghost eco-spotlight-close"
              aria-label="Close agent spotlight"
              onClick={() => onSelectAgentSpotlight(null)}
            >
              <NavIcon name="close" />
            </button>
          </div>

          <div className="eco-spotlight-body">
            {spotlight.currentTask ? (
              <button
                type="button"
                className="eco-spotlight-task"
                onClick={() => onInspectTask(spotlight.currentTask!.id)}
              >
                <span>Active / linked task</span>
                <strong>{spotlight.currentTask.title} →</strong>
              </button>
            ) : (
              <p className="eco-spotlight-standby">Standing by — no active task assigned.</p>
            )}

            {spotlightProjects.length > 0 && (
              <div className="eco-spotlight-projects">
                {spotlightProjects.map(pid => (
                  <Link
                    key={pid}
                    to={`/projects?id=${encodeURIComponent(pid)}`}
                    className="eco-spotlight-proj-pill"
                  >
                    <span style={{ background: projectVisual(pid).color }} aria-hidden="true" />
                    {projectTitle(pid)}
                  </Link>
                ))}
              </div>
            )}
          </div>

          <div className="eco-spotlight-actions">
            <button
              type="button"
              className="primary eco-spotlight-ask"
              onClick={() => onAskAboutAgent(spotlight.agent)}
            >
              <NavIcon name="sparkles" />Ask Jarvis
            </button>
            <button
              type="button"
              className="secondary"
              onClick={() => {
                onSelectAgentSpotlight(null)
                onOpenAgentProfile(spotlight.agent.id)
              }}
            >
              Full Profile →
            </button>
          </div>
        </section>
      )}
    </div>
  )
}
