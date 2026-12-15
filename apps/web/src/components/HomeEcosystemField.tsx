import { useEffect, useMemo, useRef, type CSSProperties, type MutableRefObject } from 'react'
import { Link } from 'react-router-dom'
import { projectTitle, projectVisual } from '../state/projectVisual'
import type { HomeMotionLevel } from '../state/homePreferences'
import {
  BEHAVIOR_ROW,
  getDeckHome,
  resolveAuthoritativeMeta,
  stepWorkforceSimulation,
  type LiveAgentPose,
  type PixelAgentBehavior,
  type WorkforceRuntimeActor,
} from '../state/workforceSimulation'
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
  livePosesRef?: MutableRefObject<Map<string, LiveAgentPose>>
  onHoverAgent: (id: string | null) => void
  onSelectAgentSpotlight: (id: string | null) => void
  onAskAboutAgent: (agent: Agent) => void
  onInspectTask: (taskId: string) => void
  onOpenAgentProfile: (agentId: string) => void
}

const PRIORITY_IDS = [
  'jarvis',
  'atlas',
  'forge',
  'scout',
  'venture',
  'sentinel',
  'pulse',
  'nova',
  'archive',
  'ledger',
]

export function selectFeaturedSpecialists(agents: Agent[]): Agent[] {
  if (!agents.length) return []
  const ordered = [...agents].sort((a, b) => {
    const ia = PRIORITY_IDS.indexOf(a.id.toLowerCase())
    const ib = PRIORITY_IDS.indexOf(b.id.toLowerCase())
    if (ia >= 0 && ib >= 0) return ia - ib
    if (ia >= 0) return -1
    if (ib >= 0) return 1
    return a.name.localeCompare(b.name)
  })
  return ordered.slice(0, 10)
}

export function buildAtmosphereRelayNodes(
  agents: Agent[],
  tasks: Task[],
  approvals: Approval[],
  selectedAgentId: string | null,
  hoveredAgentId: string | null,
  immersive: boolean,
): AtmosphereRelayNode[] {
  const featured = selectFeaturedSpecialists(agents)
  return featured.map((agent, idx) => {
    const home = getDeckHome(agent.id, idx, immersive)
    const visual = agentVisual(agent.id || agent.name)
    const meta = resolveAuthoritativeMeta(agent, agents, tasks, approvals)
    return {
      id: agent.id,
      xPct: home.station.xPct,
      yPct: home.station.yPct,
      stationX: home.station.xPct,
      stationY: home.station.yPct,
      color: visual.color,
      isWorking: meta.isWorking,
      isSelected: selectedAgentId === agent.id,
      isHovered: hoveredAgentId === agent.id,
      pendingGate: meta.pendingGate,
      peerId: meta.peerId,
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
  livePosesRef,
  onHoverAgent,
  onSelectAgentSpotlight,
  onAskAboutAgent,
  onInspectTask,
  onOpenAgentProfile,
}: HomeEcosystemFieldProps) {
  const fieldRef = useRef<HTMLDivElement | null>(null)
  const buttonRefs = useRef<Map<string, HTMLButtonElement>>(new Map())
  const actorsRef = useRef<Map<string, WorkforceRuntimeActor>>(new Map())
  const newlySelectedQueueRef = useRef<string | null>(null)
  const prevSelectedRef = useRef<string | null>(null)
  const syncDomNowRef = useRef<(() => void) | null>(null)

  const featured = useMemo(() => selectFeaturedSpecialists(agents), [agents])

  const agentNodes = useMemo(() => {
    return featured.map((agent, idx) => {
      const home = getDeckHome(agent.id, idx, immersive)
      const visual = agentVisual(agent.id || agent.name)
      const meta = resolveAuthoritativeMeta(agent, agents, tasks, approvals)
      const initialBehavior: PixelAgentBehavior = meta.isAlert
        ? 'alert'
        : meta.isWorking
          ? 'work'
          : 'idle'

      return {
        agent,
        idx,
        home,
        visual,
        initialBehavior,
        ...meta,
      }
    })
  }, [featured, agents, tasks, approvals, immersive])

  const simDepsRef = useRef({
    agentNodes,
    motionLevel,
    selectedAgentId,
    hoveredAgentId,
    livePosesRef,
  })

  useEffect(() => {
    simDepsRef.current = {
      agentNodes,
      motionLevel,
      selectedAgentId,
      hoveredAgentId,
      livePosesRef,
    }
    syncDomNowRef.current?.()
  }, [agentNodes, motionLevel, selectedAgentId, hoveredAgentId, livePosesRef])

  useEffect(() => {
    if (selectedAgentId && selectedAgentId !== prevSelectedRef.current) {
      newlySelectedQueueRef.current = selectedAgentId
    }
    prevSelectedRef.current = selectedAgentId
  }, [selectedAgentId])

  // Single 60 FPS RAF simulation loop updating sprite DOM styles & shared canvas refs with ZERO React rerenders
  useEffect(() => {
    const fieldEl = fieldRef.current
    if (!fieldEl) return

    let rafId = 0
    let lastTs = 0
    let isVisible = true
    let isDocHidden = typeof document !== 'undefined' ? document.hidden : false
    let reducedMotion = typeof window !== 'undefined' && typeof window.matchMedia === 'function'
      ? window.matchMedia('(prefers-reduced-motion: reduce)').matches
      : false

    const applyDomAndPose = (dt: number) => {
      const {
        agentNodes: nodes,
        motionLevel: mLvl,
        selectedAgentId: selId,
        hoveredAgentId: hovId,
        livePosesRef: posesRef,
      } = simDepsRef.current

      const motionFactor = reducedMotion
        ? 0
        : mLvl === 'minimal'
          ? 0.25
          : mLvl === 'subtle'
            ? 0.65
            : 1.0

      const newlySel = newlySelectedQueueRef.current
      newlySelectedQueueRef.current = null

      stepWorkforceSimulation(
        actorsRef.current,
        nodes.map(n => ({
          id: n.agent.id,
          seedIdx: n.idx,
          station: n.home.station,
          waypoints: n.home.waypoints,
          depthScale: n.home.depthScale,
          isWorking: n.isWorking,
          isAlert: n.isAlert,
          isCompleted: n.isCompletedCelebration,
          isSelected: selId === n.agent.id,
          isHovered: hovId === n.agent.id,
          peerId: n.peerId,
        })),
        dt,
        motionFactor,
        newlySel,
      )

      if (posesRef) {
        posesRef.current.clear()
      }

      for (const node of nodes) {
        const actor = actorsRef.current.get(node.agent.id)
        if (!actor) continue
        const btn = buttonRefs.current.get(node.agent.id)
        if (btn) {
          btn.style.left = `${actor.xPct.toFixed(2)}%`
          btn.style.top = `${actor.yPct.toFixed(2)}%`
          const rig = btn.querySelector<HTMLElement>('.agent-sprite-rig')
          if (rig) {
            rig.style.setProperty('--sprite-col', String(actor.frameCol))
            rig.style.setProperty('--sprite-row', String(BEHAVIOR_ROW[actor.behavior]))
            rig.style.setProperty('--sprite-flip', String(actor.facing))
            rig.setAttribute('data-behavior', actor.behavior)
            rig.setAttribute('data-facing', String(actor.facing))
          }
        }
        posesRef?.current.set(node.agent.id, {
          id: node.agent.id,
          xPct: actor.xPct,
          yPct: actor.yPct,
          facing: actor.facing,
          behavior: actor.behavior,
          frameCol: actor.frameCol,
          peerId: actor.peerId,
          color: node.visual.color,
          isWorking: node.isWorking,
          isSelected: selId === node.agent.id,
          isHovered: hovId === node.agent.id,
          pendingGate: node.pendingGate,
          stationX: actor.stationX,
          stationY: actor.stationY,
        })
      }
    }

    // Seed initial poses cleanly immediately on mount / dependency change
    syncDomNowRef.current = () => applyDomAndPose(0)
    applyDomAndPose(0.016)

    const stopLoop = () => {
      if (rafId) {
        cancelAnimationFrame(rafId)
        rafId = 0
      }
    }

    const tick = (ts: number) => {
      if (!isVisible || isDocHidden || reducedMotion) {
        rafId = 0
        return
      }
      if (!lastTs) lastTs = ts
      const dt = Math.min(0.05, Math.max(0.001, (ts - lastTs) / 1000))
      lastTs = ts
      applyDomAndPose(dt)
      rafId = requestAnimationFrame(tick)
    }

    const startLoop = () => {
      if (!rafId && isVisible && !isDocHidden && !reducedMotion) {
        lastTs = 0
        rafId = requestAnimationFrame(tick)
      }
    }

    startLoop()

    const handleVisibility = () => {
      isDocHidden = document.hidden
      if (isDocHidden) stopLoop()
      else startLoop()
    }
    document.addEventListener('visibilitychange', handleVisibility)

    let interObs: IntersectionObserver | null = null
    if (typeof IntersectionObserver !== 'undefined') {
      interObs = new IntersectionObserver(entries => {
        isVisible = Boolean(entries[0]?.isIntersecting ?? true)
        if (!isVisible) stopLoop()
        else startLoop()
      })
      interObs.observe(fieldEl)
    }

    let mq: MediaQueryList | null = null
    const handleMotionChange = () => {
      reducedMotion = Boolean(mq?.matches)
      if (reducedMotion) {
        stopLoop()
        applyDomAndPose(0)
      } else {
        startLoop()
      }
    }
    if (typeof window.matchMedia === 'function') {
      mq = window.matchMedia('(prefers-reduced-motion: reduce)')
      mq.addEventListener?.('change', handleMotionChange)
    }

    return () => {
      syncDomNowRef.current = null
      stopLoop()
      document.removeEventListener('visibilitychange', handleVisibility)
      interObs?.disconnect()
      mq?.removeEventListener?.('change', handleMotionChange)
    }
  }, [agentNodes.length, immersive, motionLevel, selectedAgentId])

  if (!featured.length) return null

  const spotlight = selectedAgentId ? agentNodes.find(n => n.agent.id === selectedAgentId) ?? null : null
  const spotlightProjects = spotlight
    ? [...new Set(spotlight.agentTasks.map(t => t.projectId).filter((id): id is string => Boolean(id)))].slice(0, 3)
    : []

  return (
    <div
      ref={fieldRef}
      className={`home-ecosystem-field${immersive ? ' is-immersive' : ''}`}
      data-motion={motionLevel}
      aria-label="Live Jarvis pixel specialist workforce"
    >
      {agentNodes.map(node => {
        const isSelected = spotlight?.agent.id === node.agent.id
        const isHovered = hoveredAgentId === node.agent.id
        const xPct = node.home.station.xPct
        const yPct = node.home.station.yPct
        const behavior = node.initialBehavior
        const frameCol = 0
        const facing: 1 | -1 = xPct < 50 ? 1 : -1

        const progressLabel = node.currentTask && node.isWorking
          ? `${Math.round(node.currentTask.progress ?? 0)}%`
          : node.pendingGate
            ? 'Gate'
            : ''

        const posStyle: CSSProperties = {
          left: `${xPct.toFixed(2)}%`,
          top: `${yPct.toFixed(2)}%`,
          ['--eco-accent' as string]: node.visual.color,
          ['--eco-depth' as string]: String(node.home.depthScale),
        }

        return (
          <button
            key={node.agent.id}
            ref={el => {
              if (el) buttonRefs.current.set(node.agent.id, el)
              else buttonRefs.current.delete(node.agent.id)
            }}
            type="button"
            className={`eco-agent-node${isSelected ? ' is-selected' : ''}${isHovered ? ' is-hovered' : ''}${node.isWorking ? ' is-working' : ''}${node.isAlert ? ' is-alert' : ''}`}
            style={posStyle}
            aria-pressed={isSelected}
            aria-label={`Inspect ${node.agent.name} specialist (${node.agent.role})`}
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
              behavior={behavior}
              frameCol={frameCol}
              facing={facing}
              active={node.isWorking}
              selected={isSelected}
              size={immersive ? 'lg' : 'md'}
              depthScale={node.home.depthScale}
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
          className={`eco-agent-spotlight${spotlight.home.side === 'right' ? ' is-side-right' : ''}`}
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
              behavior="ack"
              frameCol={2}
              facing={1}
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
