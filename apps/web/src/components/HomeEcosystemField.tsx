import { type CSSProperties } from 'react'
import { Link } from 'react-router-dom'
import { projectTitle, projectVisual } from '../state/projectVisual'
import type { HomeMotionLevel } from '../state/homePreferences'
import type { Agent, Approval, Task } from '../types/contracts'
import { AgentConstruct } from './AgentConstruct'
import { agentVisual } from './AgentAvatar'
import type { AtmosphereRelayNode } from './HomeAtmosphereCanvas'
import { NavIcon } from './NavIcon'
import { Status } from './Status'

interface HomeEcosystemFieldProps {
  agents: Agent[]
  tasks: Task[]
  approvals: Approval[]
  motionLevel: HomeMotionLevel
  demoPulse?: boolean
  immersive?: boolean
  selectedAgentId: string | null
  hoveredAgentId: string | null
  onHoverAgent: (id: string | null) => void
  onSelectAgentSpotlight: (id: string | null) => void
  onAskAboutAgent: (agent: Agent) => void
  onInspectTask: (taskId: string) => void
  onOpenAgentProfile: (agentId: string) => void
}

const PRIORITY_IDS = ['atlas', 'forge', 'scout', 'venture', 'pulse', 'sentinel']
const ACTIVE_STATUSES = new Set(['in_progress', 'planning', 'assigned', 'retrying'])

interface SpatialSlot {
  side: 'left' | 'right'
  xPct: number
  yPct: number
  immersiveXPct: number
  immersiveYPct: number
  depthScale: number
  roamClass: string
}

// Natural 3D-depth constellation framing Jarvis cleanly clear of HUD & bottom composer across 1280/1440/1920
const SLOTS: SpatialSlot[] = [
  {
    side: 'left',
    xPct: 14.5,
    yPct: 25,
    immersiveXPct: 16,
    immersiveYPct: 28,
    depthScale: 0.94,
    roamClass: 'roam-atlas',
  },
  {
    side: 'left',
    xPct: 11.2,
    yPct: 57,
    immersiveXPct: 18,
    immersiveYPct: 67,
    depthScale: 1.04,
    roamClass: 'roam-forge',
  },
  {
    side: 'right',
    xPct: 85.5,
    yPct: 24,
    immersiveXPct: 83.5,
    immersiveYPct: 26,
    depthScale: 0.93,
    roamClass: 'roam-scout',
  },
  {
    side: 'right',
    xPct: 89.2,
    yPct: 44,
    immersiveXPct: 86.5,
    immersiveYPct: 49,
    depthScale: 0.99,
    roamClass: 'roam-venture',
  },
  {
    side: 'right',
    xPct: 88.8,
    yPct: 67,
    immersiveXPct: 80.5,
    immersiveYPct: 72,
    depthScale: 0.97,
    roamClass: 'roam-pulse',
  },
]

export function selectFeaturedSpecialists(agents: Agent[], tasks: Task[]): Agent[] {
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

export function buildAtmosphereRelayNodes(
  agents: Agent[],
  tasks: Task[],
  approvals: Approval[],
  selectedAgentId: string | null,
  hoveredAgentId: string | null,
  immersive: boolean,
): AtmosphereRelayNode[] {
  const featured = selectFeaturedSpecialists(agents, tasks)
  return featured.map((agent, idx) => {
    const slot = SLOTS[idx]!
    const visual = agentVisual(agent.id || agent.name)
    const agentTasks = tasks.filter(
      t => t.assignedAgentIds.includes(agent.id) || t.assignedManagerId === agent.id || agent.queuedTaskIds.includes(t.id),
    )
    const isWorking = Boolean(
      agentTasks.some(t => ACTIVE_STATUSES.has(t.status))
      || !['idle', 'offline', 'completed', 'paused'].includes(agent.status),
    )
    const pendingGate = approvals.some(a => a.status === 'pending' && a.requestedByAgentId === agent.id)
    return {
      id: agent.id,
      xPct: immersive ? slot.immersiveXPct : slot.xPct,
      yPct: immersive ? slot.immersiveYPct : slot.yPct,
      color: visual.color,
      isWorking,
      isSelected: selectedAgentId === agent.id,
      isHovered: hoveredAgentId === agent.id,
      pendingGate,
    }
  })
}

export function HomeEcosystemField({
  agents,
  tasks,
  approvals,
  motionLevel,
  immersive = false,
  selectedAgentId,
  hoveredAgentId,
  onHoverAgent,
  onSelectAgentSpotlight,
  onAskAboutAgent,
  onInspectTask,
  onOpenAgentProfile,
}: HomeEcosystemFieldProps) {
  const featured = selectFeaturedSpecialists(agents, tasks)
  if (!featured.length) return null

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
    const posStyle: CSSProperties = {
      left: `${immersive ? slot.immersiveXPct : slot.xPct}%`,
      top: `${immersive ? slot.immersiveYPct : slot.yPct}%`,
      ['--eco-accent' as string]: visual.color,
      ['--eco-float-delay' as string]: `${idx * 0.72}s`,
      ['--eco-depth' as string]: String(slot.depthScale),
    }

    return {
      agent,
      slot,
      visual,
      agentTasks,
      currentTask,
      isWorking,
      pendingGate,
      posStyle,
    }
  })

  const spotlight = selectedAgentId ? agentNodes.find(n => n.agent.id === selectedAgentId) ?? null : null
  const spotlightProjects = spotlight
    ? [...new Set(spotlight.agentTasks.map(t => t.projectId).filter((id): id is string => Boolean(id)))].slice(0, 3)
    : []

  return (
    <div
      className={`home-ecosystem-field${immersive ? ' is-immersive' : ''}`}
      data-motion={motionLevel}
      aria-label="Live Jarvis autonomous robotic workforce"
    >
      {agentNodes.map(node => {
        const isSelected = spotlight?.agent.id === node.agent.id
        const isHovered = hoveredAgentId === node.agent.id
        const progressLabel = node.currentTask && ACTIVE_STATUSES.has(node.currentTask.status)
          ? `${Math.round(node.currentTask.progress ?? 0)}%`
          : node.pendingGate
            ? 'Gate'
            : ''

        return (
          <button
            key={node.agent.id}
            type="button"
            className={`eco-agent-node ${node.slot.roamClass}${isSelected ? ' is-selected' : ''}${isHovered ? ' is-hovered' : ''}${node.isWorking ? ' is-working' : ''}`}
            style={node.posStyle}
            aria-pressed={isSelected}
            aria-label={`Inspect ${node.agent.name} construct (${node.agent.role})`}
            onMouseEnter={() => onHoverAgent(node.agent.id)}
            onMouseLeave={() => onHoverAgent(null)}
            onFocus={() => onHoverAgent(node.agent.id)}
            onBlur={() => onHoverAgent(null)}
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
              size={immersive ? 'lg' : 'md'}
              depthScale={node.slot.depthScale}
            />
            <span className="eco-callsign">
              <i
                className="eco-callsign-led"
                style={{
                  background: node.isWorking ? '#34d399' : node.pendingGate ? '#fbbf24' : node.visual.color,
                }}
                aria-hidden="true"
              />
              <strong>{node.agent.name}</strong>
              {progressLabel && <em>{progressLabel}</em>}
            </span>
          </button>
        )
      })}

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
              size="sm"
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
              <p className="eco-spotlight-standby">Standing by · {spotlight.agent.statusMessage}</p>
            )}

            {spotlightProjects.length > 0 && (
              <div className="eco-spotlight-projects">
                {spotlightProjects.map(pid => (
                  <Link
                    key={pid}
                    to={'/projects?id=' + encodeURIComponent(pid)}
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
              className="eco-spotlight-ask"
              onClick={() => onAskAboutAgent(spotlight.agent)}
            >
              <NavIcon name="sparkles" />
              <span>Ask Jarvis</span>
            </button>
            <button
              type="button"
              className="secondary"
              onClick={() => onOpenAgentProfile(spotlight.agent.id)}
            >
              Full Profile →
            </button>
          </div>
        </section>
      )}
    </div>
  )
}
