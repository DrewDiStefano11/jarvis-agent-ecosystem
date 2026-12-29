import { applyDensity, readPrefs } from './state/preferences'
import { JarvisCommand } from './components/JarvisCommand'
import { lazy, Suspense, useLayoutEffect, useState } from 'react'
import { Link, NavLink, Route, Routes, useLocation } from 'react-router-dom'
import { MotionConfig, motion } from 'motion/react'
import { AgentDetails, TaskDetails } from './components/Details'
import { NavIcon } from './components/NavIcon'
import { Status } from './components/Status'
import { navigationLinks as links, ShellNavigation } from './components/ShellNavigation'
import { useAppStore } from './state/AppStore'
import { Home } from './pages/Home'
import { Dashboard } from './pages/Dashboard'
import { Tasks } from './pages/Tasks'
import { Agents } from './pages/Agents'
import { Audit } from './pages/Audit'
import { BusinessLab } from './pages/BusinessLab'

const Projects = lazy(() => import('./pages/Projects').then(module => ({ default: module.Projects })))
const Memory = lazy(() => import('./pages/Memory').then(module => ({ default: module.Memory })))
const PersonalMemory = lazy(() => import('./pages/PersonalMemory').then(module => ({ default: module.PersonalMemory })))
const Analytics = lazy(() => import('./pages/Analytics').then(module => ({ default: module.Analytics })))
const Evolution = lazy(() => import('./pages/Evolution').then(module => ({ default: module.Evolution })))
const Approvals = lazy(() => import('./pages/Approvals').then(module => ({ default: module.Approvals })))
const Inbox = lazy(() => import('./pages/Inbox').then(module => ({ default: module.Inbox })))
const Library = lazy(() => import('./pages/Library').then(module => ({ default: module.Library })))
const Documents = lazy(() => import('./pages/Documents').then(module => ({ default: module.Documents })))
const System = lazy(() => import('./pages/System').then(module => ({ default: module.System })))
const Models = lazy(() => import('./pages/Models').then(module => ({ default: module.Models })))
const Runtime = lazy(() => import('./pages/Runtime').then(module => ({ default: module.Runtime })))
const Office = lazy(() => import('./pages/Office').then(module => ({ default: module.Office })))
const Settings = lazy(() => import('./pages/Settings').then(module => ({ default: module.Settings })))

const routeTitles: Record<string, string> = Object.fromEntries(links.map(link => [link.to, link.label]))
const pinKey = 'jarvis.navigation.pins.v1'

function readPins(): string[] {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(pinKey) ?? '[]')
    return Array.isArray(value) ? links.map(link => link.to).filter(path => value.includes(path)) : []
  } catch {
    return []
  }
}

function RouteTitle({ pins, toggle }: { pins: string[]; toggle: (path: string) => void }) {
  const { pathname } = useLocation()
  useLayoutEffect(() => {
    document.title = `${routeTitles[pathname] ?? 'Not found'} · Jarvis`
  }, [pathname])
  const path = pathname === '/work' ? '/tasks' : pathname
  const label = routeTitles[path]
  const pinned = pins.includes(path)
  return label ? (
    <div className="route-name">
      <strong>{label}</strong>
      <button
        className="pin-page"
        aria-label={'Pin ' + label}
        aria-pressed={pinned}
        title={pinned ? 'Unpin from sidebar' : 'Pin to sidebar'}
        onClick={() => toggle(path)}
      >
        <NavIcon name="pin" />
      </button>
    </div>
  ) : null
}

function NotFound() {
  return (
    <section className="empty">
      <h1>Page not found</h1>
      <p>The requested Jarvis view does not exist.</p>
      <Link className="primary" to="/mission-control">Return to overview</Link>
    </section>
  )
}

export default function App() {
  const location = useLocation()
  const [controlError, setControlError] = useState('')
  const [controlBusy, setControlBusy] = useState(false)
  const [pins, setPins] = useState(readPins)
  const togglePin = (path: string) => {
    const next = pins.includes(path) ? pins.filter(item => item !== path) : [...pins, path]
    setPins(next)
    try { localStorage.setItem(pinKey, JSON.stringify(next)) } catch { /* Keep this session usable. */ }
  }
  const [collapsed, setCollapsed] = useState(false)
  const [more, setMore] = useState(false)
  const [refreshing, setRefreshing] = useState(false)
  const { loading, error, system, connection, lastSync, resyncRequired, approvals, action, refresh, selectedAgentId, selectedTaskId, demoPulse, toggleDemoPulse } = useAppStore()
  const pending = approvals.filter(approval => approval.status === 'pending').length
  const stale = Boolean(error || resyncRequired || connection !== 'connected')

  useLayoutEffect(() => {
    applyDensity(readPrefs().density)
  }, [])

  if (loading) {
    return (
      <main className="shell-loading" aria-busy="true" aria-live="polite">
        <div className="loading-brand">JARVIS <span>Command Workspace</span></div>
        <h1>Synchronizing Jarvis</h1>
        <p>Loading the latest Hub state…</p>
        <div className="shell-skeleton" aria-hidden="true"><div /><div /><div /><div /></div>
      </main>
    )
  }

  const control = async () => {
    const resume = system?.emergencyStop
    if (!system || controlBusy || (resume && stale)) return
    if (!window.confirm(resume
      ? 'Resume the system? Existing backend authorization and recovery rules still apply.'
      : 'Stop the system? This interrupts active work and office movement. Review recovery before resuming.')) return
    setControlBusy(true)
    setControlError('')
    try { await action(resume ? '/api/system/resume' : '/api/system/emergency-stop') }
    catch (caught) { setControlError(caught instanceof Error ? caught.message : 'System control failed') }
    finally { setControlBusy(false) }
  }

  return (
    <MotionConfig reducedMotion="user">
      <div className={`shell mission-shell${collapsed ? ' sidebar-collapsed' : ''}`}>
        <a className="skip-link" href="#main-content">Skip to content</a>
        <aside className="sidebar">
          <div className="brand">
            <div className="brand-mark">
              <span className="brand-orb" aria-hidden="true"><NavIcon name="sparkles" /></span>
              <div>
                <strong>JARVIS</strong>
                <small>AI Operating System</small>
              </div>
            </div>
            <button
              className="collapse-button"
              aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
              aria-expanded={!collapsed}
              onClick={() => setCollapsed(value => !value)}
            >
              <NavIcon name="collapse" />
            </button>
          </div>
          <ShellNavigation pins={pins} collapsed={collapsed} pending={pending} />
          <div className="sidebar-foot">
            <span className="workspace-symbol" aria-hidden="true"><NavIcon name="office" /></span>
            <div>
              <strong>{import.meta.env.VITE_SHOWCASE ? 'Preview workspace' : 'Local workspace'}</strong>
              <small>{import.meta.env.VITE_SHOWCASE ? 'Sample data only' : 'Local execution is opt-in'}</small>
            </div>
          </div>
        </aside>
        <div className="workspace">
          <header className="topbar">
            <RouteTitle pins={pins} toggle={togglePin} />
            <JarvisCommand />
            <div className="system-summary">
              {import.meta.env.VITE_SHOWCASE
                ? (
                  <>
                    <strong className="preview-label">Demo · Read only</strong>
                    <button
                      type="button"
                      className="demo-pulse-btn"
                      aria-pressed={Boolean(demoPulse)}
                      onClick={() => toggleDemoPulse?.()}
                      title="Toggle simulated progress & agent state animation in preview"
                    >
                      <span className="demo-pulse-dot" aria-hidden="true" />
                      {demoPulse ? 'Simulated motion' : 'Live demo'}
                    </button>
                  </>
                )
                : <Status value={connection} />}
              <span className="desktop-only">{import.meta.env.VITE_SHOWCASE ? 'Sample data' : stale ? 'Last-known state' : 'Live state'}</span>
            </div>
            <div className="top-actions">
              <button
                className="emergency"
                disabled={import.meta.env.VITE_SHOWCASE || controlBusy || !system || Boolean(system.emergencyStop && stale)}
                onClick={() => void control()}
              >
                {controlBusy ? 'Awaiting acknowledgement…' : system?.emergencyStop ? 'Resume system' : 'Emergency stop'}
              </button>
            </div>
          </header>
          <main id="main-content" className="content" tabIndex={-1}>
            {stale && !import.meta.env.VITE_SHOWCASE && (
              <div className="sync-banner" role="status">
                <div>
                  <strong>Data may be stale</strong>
                  <p>
                    {error ?? (resyncRequired ? 'Reconciling an event sequence gap.' : 'The event stream is disconnected; HTTP refresh remains available.')}{' '}
                    Last synchronized: {lastSync ? new Date(lastSync).toLocaleString() : 'never'}.
                  </p>
                </div>
                <button
                  className="secondary"
                  disabled={refreshing}
                  onClick={async () => { setRefreshing(true); try { await refresh() } finally { setRefreshing(false) } }}
                >
                  {refreshing ? 'Refreshing…' : 'Refresh state'}
                </button>
              </div>
            )}
            {controlError && <p role="alert">{controlError}</p>}
            <motion.div
              key={location.pathname}
              initial={{ opacity: 0.96, y: 4 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.14, ease: [0.2, 0, 0, 1] }}
              className="route-stage-frame"
            >
              <Suspense fallback={<p role="status">Loading workspace...</p>}>
                <Routes>
                  <Route path="/" element={<Home />} />
                  <Route path="/projects" element={<Projects />} />
                  <Route path="/memory" element={<Memory />} />
                  {!import.meta.env.VITE_SHOWCASE && <Route path="/memory/personal" element={<PersonalMemory />} />}
                  <Route path="/analytics" element={<Analytics />} />
                  <Route path="/evolution" element={<Evolution />} />
                  <Route path="/mission-control" element={<Dashboard />} />
                  <Route path="/work" element={<Tasks />} />
                  <Route path="/inbox" element={<Inbox />} />
                  <Route path="/library" element={<Library />} />
                  <Route path="/library/documents" element={<Documents />} />
                  <Route path="/tasks" element={<Tasks />} />
                  <Route path="/agents" element={<Agents />} />
                  <Route path="/approvals" element={<Approvals />} />
                  <Route path="/audit" element={<Audit />} />
                  <Route path="/runtime" element={<Runtime />} />
                  <Route path="/lab" element={<BusinessLab />} />
                  <Route path="/office" element={<Suspense fallback={<p>Loading office…</p>}><Office /></Suspense>} />
                  <Route path="/system" element={<System />} />
                  <Route path="/models" element={<Models />} />
                  <Route path="/settings" element={<Settings />} />
                  <Route path="*" element={<NotFound />} />
                </Routes>
              </Suspense>
            </motion.div>
          </main>
          <nav className={`mobile-nav${more ? ' mobile-nav-expanded' : ''}`} aria-label="Mobile primary">
            {links.filter(link => 'mobile' in link && link.mobile).map(link => (
              <NavLink key={link.to} to={link.to} end={link.to === '/'} className="mobile-main-link" aria-label={link.label} onClick={() => setMore(false)}>
                <NavIcon name={link.icon} /><small>{link.label}</small>
              </NavLink>
            ))}
            <button
              className="mobile-more"
              aria-expanded={more}
              aria-label={more ? 'Close more navigation' : 'More navigation'}
              onClick={() => setMore(value => !value)}
            >
              <span aria-hidden="true">{more ? '×' : '•••'}</span><small>More</small>
            </button>
            {more && links.filter(link => !('mobile' in link && link.mobile)).map(link => (
              <NavLink
                key={link.to}
                to={link.to}
                className="mobile-extra-link"
                aria-label={link.to === '/approvals' && pending > 0 ? `${link.label}, ${pending} pending approval records` : link.label}
                onClick={() => setMore(false)}
              >
                <NavIcon name={link.icon} /><small>{link.label}</small>
              </NavLink>
            ))}
          </nav>
        </div>
        {selectedAgentId && <AgentDetails />}
        {selectedTaskId && <TaskDetails />}
      </div>
    </MotionConfig>
  )
}
