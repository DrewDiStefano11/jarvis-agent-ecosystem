import { useEffect, useRef, type CSSProperties, type KeyboardEvent, type ReactNode } from 'react'
import { Link, useInRouterContext } from 'react-router-dom'
import { useAppStore } from '../state/AppStore'
import { projectTitle, projectVisual } from '../state/projectVisual'
import { AgentAvatar } from './AgentAvatar'
import { NavIcon } from './NavIcon'
import { Progress, Status } from './Status'
export { TaskDetails } from './TaskDetails'

function useDialogFocus(onClose: () => void) {
  const dialogRef = useRef<HTMLElement>(null)
  useEffect(() => {
    const previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null
    const dialog = dialogRef.current
    const closeButton = dialog?.querySelector<HTMLElement>('.close')
    ;(closeButton ?? dialog)?.focus()
    return () => previousFocus?.focus()
  }, [])

  const onKeyDown = (event: KeyboardEvent<HTMLElement>) => {
    if (event.key === 'Escape') {
      event.preventDefault()
      onClose()
      return
    }
    if (event.key !== 'Tab') return
    const focusable = Array.from(
      event.currentTarget.querySelectorAll<HTMLElement>(
        'button:not([disabled]), a[href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
      ),
    ).filter((element) => !element.hidden)
    if (!focusable.length) {
      event.preventDefault()
      event.currentTarget.focus()
      return
    }
    const first = focusable[0]
    const last = focusable[focusable.length - 1]
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault()
      last?.focus()
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault()
      first?.focus()
    }
  }
  return { dialogRef, onKeyDown }
}

function DrawerLink({
  to,
  className,
  style,
  onClick,
  children,
}: {
  to: string
  className?: string
  style?: CSSProperties
  onClick?: () => void
  children: ReactNode
}) {
  const inRouter = useInRouterContext()
  if (!inRouter) {
    return (
      <a
        href={to}
        className={className}
        style={style}
        onClick={event => {
          event.preventDefault()
          onClick?.()
        }}
      >
        {children}
      </a>
    )
  }
  return (
    <Link to={to} className={className} style={style} onClick={onClick}>
      {children}
    </Link>
  )
}

export function AgentDetails() {
  const {
    agents = [],
    departments = [],
    tasks = [],
    auditEvents = [],
    selectedAgentId,
    selectAgent,
    selectTask,
  } = useAppStore()
  const close = () => selectAgent(null)
  const { dialogRef, onKeyDown } = useDialogFocus(close)
  const agent = agents.find(a => a.id === selectedAgentId)
  if (!agent) return null

  const manager = agents.find(a => a.id === agent.managerId)
  const department = departments.find(d => d.id === agent.departmentId)
  const task = tasks.find(t => t.id === agent.currentTaskId)
  const agentTasks = tasks.filter(
    t => t.assignedAgentIds.includes(agent.id) || t.assignedManagerId === agent.id || agent.queuedTaskIds.includes(t.id),
  )
  const projectIds = [...new Set(agentTasks.map(t => t.projectId).filter((id): id is string => Boolean(id)))]
  const associatedProjects = projectIds.map(id => ({
    id,
    title: projectTitle(id),
    visual: projectVisual(id),
  }))
  const recentEvents = auditEvents
    .filter(e => e.actorAgentId === agent.id)
    .slice(0, 4)

  const openTask = (taskId: string) => {
    selectAgent(null)
    selectTask?.(taskId)
  }

  const askJarvis = () => {
    selectAgent(null)
    window.dispatchEvent(
      new CustomEvent('jarvis:ask', {
        detail: {
          prompt: `Summarize ${agent.name}'s active workload, recent outputs, and blockers`,
          contextLabel: `Agent · ${agent.name}`,
        },
      }),
    )
  }

  const completionPct = Math.round(agent.performance.completionRate * 100)
  const accuracyPct = Math.round(agent.performance.accuracyScore * 100)
  const reliabilityPct = Math.round(agent.performance.reliabilityScore * 100)

  return (
    <div className="drawer-backdrop" onClick={close}>
      <section
        ref={dialogRef}
        tabIndex={-1}
        className="drawer agent-detail-drawer"
        role="dialog"
        aria-modal="true"
        aria-labelledby="agent-title"
        onKeyDown={onKeyDown}
        onClick={e => e.stopPropagation()}
      >
        <button className="icon-button close" onClick={close} aria-label="Close agent details">
          ×
        </button>

        <div className="agent-drawer-hero">
          <AgentAvatar id={agent.id} name={agent.name} size="lg" active={agent.status !== 'idle'} />
          <div className="agent-drawer-hero-text">
            <p className="eyebrow">{agent.isTemporary ? 'Temporary simulated agent' : 'Permanent simulated agent'}</p>
            <h2 id="agent-title">{agent.name}</h2>
            <p className="agent-drawer-sub">
              {agent.role}
              {department ? ` · ${department.name}` : ''}
            </p>
          </div>
        </div>

        <div className="agent-drawer-status-row">
          <Status value={agent.status} />
          <div className="agent-drawer-progress">
            <Progress value={agent.progress} />
          </div>
        </div>

        <p>{agent.description}</p>

        <div className="agent-drawer-actions">
          <DrawerLink to={`/agents?agent=${encodeURIComponent(agent.id)}`} className="agent-drawer-link-btn" onClick={close}>
            <NavIcon name="agents" /> Focus on Agents Canvas
          </DrawerLink>
          <DrawerLink to={`/tasks?agent=${encodeURIComponent(`agent:${agent.id}`)}`} className="agent-drawer-link-btn" onClick={close}>
            <NavIcon name="tasks" /> View Tasks ({agentTasks.length})
          </DrawerLink>
          <button type="button" className="agent-drawer-link-btn is-accent" onClick={askJarvis}>
            <NavIcon name="overview" /> Ask Jarvis
          </button>
        </div>

        <dl className="details-grid">
          <div>
            <dt>Manager</dt>
            <dd>
              {manager ? (
                <button type="button" className="agent-drawer-inline-btn" onClick={() => selectAgent(manager.id)}>
                  {manager.name} →
                </button>
              ) : (
                'None'
              )}
            </dd>
          </div>
          <div>
            <dt>Current task</dt>
            <dd>
              {task ? (
                <button type="button" className="agent-drawer-inline-btn" onClick={() => openTask(task.id)}>
                  {task.title} →
                </button>
              ) : (
                'None'
              )}
            </dd>
          </div>
          <div>
            <dt>Queue</dt>
            <dd>{agent.queuedTaskIds.length}</dd>
          </div>
          <div>
            <dt>Reliability</dt>
            <dd>{reliabilityPct}%</dd>
          </div>
          <div>
            <dt>Office</dt>
            <dd>
              {agent.office.zone} · {agent.office.deskId}
            </dd>
          </div>
          <div>
            <dt>Manifest</dt>
            <dd>{agent.version}</dd>
          </div>
          <div>
            <dt>Deployment</dt>
            <dd>{agent.deploymentStatus}</dd>
          </div>
          <div>
            <dt>Memory</dt>
            <dd>
              <DrawerLink to={`/memory?node=${encodeURIComponent(`agent:${agent.id}`)}`} className="agent-drawer-inline-link" onClick={close}>
                Fixture-only placeholder · Memory →
              </DrawerLink>
            </dd>
          </div>
        </dl>

        {associatedProjects.length > 0 && (
          <>
            <h3>Projects</h3>
            <div className="agent-drawer-pills">
              {associatedProjects.map(project => (
                <DrawerLink
                  key={project.id}
                  to={`/projects?id=${encodeURIComponent(project.id)}`}
                  className="agent-drawer-project-pill"
                  onClick={close}
                  style={{ ['--proj-color' as string]: project.visual.color }}
                >
                  <span className="agent-drawer-project-dot" style={{ background: project.visual.color }} aria-hidden="true" />
                  {project.title}
                </DrawerLink>
              ))}
            </div>
          </>
        )}

        {agentTasks.length > 0 && (
          <>
            <h3>Assigned & queued tasks</h3>
            <div className="agent-drawer-list">
              {agentTasks.slice(0, 6).map(item => (
                <button
                  key={item.id}
                  type="button"
                  className="agent-drawer-task-row"
                  onClick={() => openTask(item.id)}
                >
                  <span className="agent-drawer-task-title">{item.title}</span>
                  <Status value={item.status} />
                </button>
              ))}
            </div>
          </>
        )}

        <h3>Goals</h3>
        <ul>
          {agent.goals.map(x => (
            <li key={x}>{x}</li>
          ))}
        </ul>

        <h3>Capabilities</h3>
        <div className="chips">
          {agent.capabilities.map(x => (
            <span key={x}>{x}</span>
          ))}
        </div>

        <h3>Tool policy</h3>
        <p>
          <strong>Allowed:</strong> {agent.allowedTools.join(', ') || 'None'}
        </p>
        <p>
          <strong>Denied:</strong> {agent.deniedTools.join(', ')}
        </p>

        <h3>Performance</h3>
        <p>
          {completionPct}% completion · {accuracyPct}% accuracy · {agent.performance.failedTaskCount} failed task(s) ·{' '}
          {agent.performance.userCorrectionCount} correction(s)
        </p>
        <div className="agent-drawer-bars">
          <div>
            <span>Completion</span>
            <div className="agent-drawer-bar">
              <div style={{ width: `${completionPct}%` }} />
            </div>
            <strong>{completionPct}%</strong>
          </div>
          <div>
            <span>Accuracy</span>
            <div className="agent-drawer-bar">
              <div style={{ width: `${accuracyPct}%` }} />
            </div>
            <strong>{accuracyPct}%</strong>
          </div>
          <div>
            <span>Reliability</span>
            <div className="agent-drawer-bar">
              <div style={{ width: `${reliabilityPct}%` }} />
            </div>
            <strong>{reliabilityPct}%</strong>
          </div>
        </div>

        <h3>
          Recent activity{' '}
          <DrawerLink to={`/audit?actor=${encodeURIComponent(`actor:${agent.id}`)}`} className="agent-drawer-head-link" onClick={close}>
            View all →
          </DrawerLink>
        </h3>
        {recentEvents.length > 0 ? (
          <ul className="agent-drawer-events">
            {recentEvents.map(event => (
              <li key={event.id}>
                <span>{event.summary}</span>
                <time dateTime={event.timestamp}>{new Date(event.timestamp).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}</time>
              </li>
            ))}
          </ul>
        ) : (
          <p className="muted">No loaded audit events for this agent.</p>
        )}
      </section>
    </div>
  )
}
