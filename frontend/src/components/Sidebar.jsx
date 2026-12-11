import { useState } from 'react'
import { Link, useLocation, useSearchParams } from 'react-router-dom'
import {
  Lightbulb,
  ScrollText,
  LayoutGrid,
  MessageSquare,
  ImageIcon,
  Film,
  Wand2,
  UserRound,
  PackageCheck,
  Settings,
  Menu,
  X,
} from 'lucide-react'

// The studio reads as a pipeline: plan the project, then produce the output.
export const NAV_GROUPS = [
  {
    title: 'Plan',
    items: [
      { to: '/creative?focus=concept', label: 'Idea', icon: Lightbulb, step: 'concept' },
      { to: '/creative?focus=screenplay', label: 'Script', icon: ScrollText, step: 'screenplay' },
      { to: '/creative?focus=storyboard', label: 'Storyboard', icon: LayoutGrid, step: 'storyboard' },
      { to: '/creative?focus=dialogue', label: 'Dialogues', icon: MessageSquare, step: 'dialogue' },
    ],
  },
  {
    title: 'Produce',
    items: [
      { to: '/', label: 'Image', icon: ImageIcon },
      { to: '/video', label: 'Video', icon: Film },
      { to: '/image-editing', label: 'Editing', icon: Wand2 },
      { to: '/unavailable/lip-sync', label: 'Lip Sync', icon: UserRound },
      { to: '/gallery', label: 'Final output', icon: PackageCheck },
    ],
  },
]

export const NAV_ITEMS = NAV_GROUPS.flatMap((group) => group.items)

// Routes that exist but have no implemented feature yet. Used by App to mount
// an "unavailable" screen; not rendered in the sidebar (it appears in NAV_GROUPS).
export const NAV_UNAVAILABLE = [
  { to: '/unavailable/lip-sync', label: 'Lip Sync', icon: UserRound, feature: 'Lip Sync' },
  { to: '/unavailable/audio', label: 'Audio', icon: MessageSquare, feature: 'Audio' },
  { to: '/unavailable/agents', label: 'Agents', icon: Lightbulb, feature: 'Agents' },
]

export function Sidebar({ footer }) {
  const [open, setOpen] = useState(false)
  const location = useLocation()
  const [params] = useSearchParams()
  const focus = params.get('focus') || 'concept'

  const isActive = (item) =>
    item.step
      ? location.pathname === '/creative' && focus === item.step
      : location.pathname === item.to

  const itemClass = (active) =>
    `flex min-h-[40px] items-center gap-3 rounded-lg px-3 text-sm transition-colors duration-150 ${
      active ? 'bg-primary/10 text-primary' : 'text-secondary hover:bg-card-bg hover:text-text'
    }`

  const content = (
    <div className="flex h-full flex-col">
      <Link to="/" className="flex items-center gap-2 px-4 py-4" onClick={() => setOpen(false)}>
        <div className="h-8 w-8 rounded-xl bg-gradient-to-br from-primary to-accent" aria-hidden="true" />
        <div className="min-w-0">
          <div className="truncate text-sm font-semibold">AIVG Studio</div>
          <div className="truncate text-xs text-muted">Create end to end</div>
        </div>
      </Link>
      <nav aria-label="Main" className="flex-1 space-y-4 overflow-y-auto px-3 py-2">
        {NAV_GROUPS.map((group) => (
          <div key={group.title} className="space-y-1">
            <div className="px-3 pb-1 text-[11px] font-semibold uppercase tracking-wider text-muted">
              {group.title}
            </div>
            {group.items.map((item) => {
              const Icon = item.icon
              const active = isActive(item)
              return (
                <Link
                  key={item.to}
                  to={item.to}
                  className={itemClass(active)}
                  aria-current={active ? 'page' : undefined}
                  onClick={() => setOpen(false)}
                >
                  <Icon size={17} aria-hidden="true" /> {item.label}
                </Link>
              )
            })}
          </div>
        ))}
      </nav>
      <div className="space-y-2 border-t border-border p-3">
        <Link
          to="/settings"
          className={itemClass(location.pathname === '/settings')}
          aria-current={location.pathname === '/settings' ? 'page' : undefined}
          onClick={() => setOpen(false)}
        >
          <Settings size={17} aria-hidden="true" /> Settings
        </Link>
        {footer}
      </div>
    </div>
  )

  return (
    <>
      {/* Desktop sidebar */}
      <aside className="fixed inset-y-0 left-0 z-30 hidden w-64 border-r border-border bg-panel-bg lg:block">{content}</aside>

      {/* Mobile top bar with hamburger */}
      <header className="header-gradient fixed inset-x-0 top-0 z-40 flex h-14 items-center justify-between border-b border-border bg-panel-bg px-3 lg:hidden">
        <Link to="/" className="flex items-center gap-2" onClick={() => setOpen(false)}>
          <div className="h-7 w-7 rounded-lg bg-gradient-to-br from-primary to-accent" aria-hidden="true" />
          <span className="truncate text-sm font-semibold">AIVG Studio</span>
        </Link>
        <button
          type="button"
          onClick={() => setOpen(true)}
          title="Open navigation menu"
          aria-label="Open navigation menu"
          aria-expanded={open}
          className="flex h-11 w-11 items-center justify-center rounded-xl text-secondary transition-colors duration-150 hover:bg-card-bg hover:text-text"
        >
          <Menu size={20} aria-hidden="true" />
        </button>
      </header>

      {/* Mobile drawer */}
      {open ? (
        <div className="fixed inset-0 z-50 lg:hidden" role="dialog" aria-modal="true">
          <div className="absolute inset-0 bg-black/70" onClick={() => setOpen(false)} aria-hidden="true" />
          <div className="absolute inset-y-0 left-0 w-72 max-w-[85vw] border-r border-border bg-panel-bg">
            <button
              type="button"
              onClick={() => setOpen(false)}
              title="Close menu"
              aria-label="Close menu"
              className="absolute right-2 top-2 flex h-11 w-11 items-center justify-center rounded-xl text-secondary transition-colors duration-150 hover:bg-card-bg hover:text-text"
            >
              <X size={20} aria-hidden="true" />
            </button>
            {content}
          </div>
        </div>
      ) : null}
    </>
  )
}

export default Sidebar
