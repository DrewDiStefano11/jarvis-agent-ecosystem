import { NavLink } from 'react-router-dom'
import { NavIcon } from './NavIcon'

export const navigationGroups = [
  {
    label: 'Workspace',
    links: [
      { to: '/', label: 'Home', icon: 'overview', mobile: true },
      { to: '/projects', label: 'Projects', icon: 'folder', mobile: true },
      { to: '/tasks', label: 'Tasks', icon: 'tasks', mobile: true },
      { to: '/inbox', label: 'Inbox', icon: 'inbox', mobile: true },
      { to: '/mission-control', label: 'Overview', icon: 'distribution', mobile: false },
      { to: '/approvals', label: 'Approvals', icon: 'approvals', mobile: false },
    ],
  },
  {
    label: 'Intelligence',
    links: [
      { to: '/agents', label: 'Agents', icon: 'agents', mobile: false },
      { to: '/memory', label: 'Memory', icon: 'memory', mobile: false },
      ...(!import.meta.env.VITE_SHOWCASE ? [{ to: '/memory/personal', label: 'Personal memory', icon: 'memory', mobile: false } as const] : []),
      { to: '/library', label: 'Library', icon: 'library', mobile: false },
      { to: '/library/documents', label: 'Documents', icon: 'library', mobile: false },
      { to: '/evolution', label: 'Evolution', icon: 'evolution', mobile: false },
      { to: '/audit', label: 'Activity', icon: 'activity', mobile: false },
      { to: '/lab', label: 'Business Lab', icon: 'lab', mobile: false },
    ],
  },
  {
    label: 'Infrastructure',
    links: [
      { to: '/analytics', label: 'Analytics', icon: 'analytics', mobile: false },
      { to: '/models', label: 'AI providers', icon: 'provider', mobile: false },
      { to: '/system', label: 'System', icon: 'system', mobile: false },
      { to: '/runtime', label: 'Planning', icon: 'planning', mobile: true },
      { to: '/office', label: 'Office', icon: 'office', mobile: false },
      { to: '/settings', label: 'Settings', icon: 'sliders', mobile: false },
    ],
  },
] as const

export const navigationLinks = navigationGroups.flatMap(group => [...group.links])

export function ShellNavigation({ collapsed, pending, pins }: { collapsed: boolean; pending: number; pins: string[] }) {
  const groups = [
    { label: 'Pinned', links: navigationLinks.filter(link => pins.includes(link.to)) },
    ...navigationGroups.map(group => ({
      label: group.label,
      links: group.links.filter(link => !pins.includes(link.to)),
    })),
  ].filter(group => group.links.length)

  return (
    <nav aria-label="Primary">
      {groups.map(group => (
        <div className="nav-group" key={group.label}>
          <span className="nav-group-label">{group.label}</span>
          {group.links.map(({ to, label, icon }) => (
            <NavLink
              key={to}
              to={to}
              end={to === '/' || to === '/library' || to === '/memory'}
              title={collapsed ? label : undefined}
              aria-label={to === '/approvals' && pending > 0 ? `${label}, ${pending} pending approval records` : label}
            >
              <NavIcon name={icon} />
              <span className="nav-label">{label}</span>
              {to === '/approvals' && pending > 0 && (
                <span className="nav-count" aria-hidden="true">
                  {pending}
                </span>
              )}
            </NavLink>
          ))}
        </div>
      ))}
    </nav>
  )
}
