import {
  ArrowRightFromLine, FolderGit2, LayoutDashboard, Menu, Plus, Settings2, X,
} from 'lucide-react'
import { createContext, useContext, useState, type ReactNode } from 'react'
import { NavLink, useLocation, useNavigate } from 'react-router-dom'
import { Brand } from '../components/Brand'
import { ImportDialog } from '../components/ImportDialog'
import { useSession } from '../hooks/useSession'
import { displayName, initials, isDemoAccount } from '../utils/format'

interface AppShellProps {
  compact?: boolean
  children: ReactNode
}

const navigation = [
  { label: 'Overview', path: '/', icon: LayoutDashboard },
  { label: 'Repositories', path: '/repositories', icon: FolderGit2 },
  { label: 'Settings', path: '/settings', icon: Settings2 },
]

const ImportContext = createContext<() => void>(() => {})

export function useRepositoryImport() {
  return useContext(ImportContext)
}

export function AppShell({ compact = false, children }: AppShellProps) {
  const [showImport, setShowImport] = useState(false)
  const [mobileNav, setMobileNav] = useState(false)
  const { session, signOut } = useSession()
  const navigate = useNavigate()
  const location = useLocation()
  const user = session?.user
  const name = user ? displayName(user) : 'Account'
  const currentPage = navigation.find(({ path }) => path === location.pathname)?.label ?? 'Repositories'
  const isDemo = user ? isDemoAccount(user.email) : false

  function openImport() {
    setMobileNav(false)
    setShowImport(true)
  }

  return (
    <div className={`app-shell${compact ? ' app-shell-compact' : ''}`}>
      <aside className={`sidebar${mobileNav ? ' sidebar-open' : ''}`} aria-label="Workspace navigation">
        <div className="sidebar-brand">
          <Brand compact={compact} />
          <button type="button" className="icon-button mobile-close" onClick={() => setMobileNav(false)} aria-label="Close navigation"><X size={19} /></button>
        </div>
        <div className="sidebar-main">
          {!compact && <p className="nav-heading">Workspace</p>}
          <nav className="nav-links">
            {navigation.map(({ label, path, icon: Icon }) => (
              <NavLink
                key={path}
                to={path}
                end={path === '/'}
                title={compact ? label : undefined}
                aria-label={label}
                onClick={() => setMobileNav(false)}
              >
                <Icon size={17} strokeWidth={1.85} />
                {!compact && <span>{label}</span>}
              </NavLink>
            ))}
          </nav>
          {compact && <button type="button" className="icon-button compact-import" onClick={openImport} aria-label="Import repository" title="Import repository"><Plus size={19} /></button>}
        </div>
        <div className="sidebar-bottom">
          <NavLink className="account-link" to="/settings" aria-label="Account settings" title={compact ? name : undefined} onClick={() => setMobileNav(false)}>
            <span className="avatar">{initials(name)}</span>
            {!compact && (
              <span className="account-copy">
                <strong>{name}</strong>
                <span>{isDemo ? 'Demo workspace' : 'Personal workspace'}</span>
              </span>
            )}
          </NavLink>
          {!compact && (
            <button className="icon-button sign-out" type="button" title="Sign out" aria-label="Sign out" onClick={() => { signOut(); navigate('/login') }}>
              <ArrowRightFromLine size={16} />
            </button>
          )}
        </div>
      </aside>
      {mobileNav && <button type="button" className="mobile-overlay" onClick={() => setMobileNav(false)} aria-label="Close navigation" />}
      <div className="shell-main">
        {!compact && (
          <header className="topbar">
            <div className="topbar-start">
              <button type="button" className="icon-button mobile-menu" aria-label="Open navigation" onClick={() => setMobileNav(true)}><Menu size={20} /></button>
              <span className="topbar-section">Workspace</span><span className="topbar-divider">/</span><span>{currentPage}</span>
            </div>
            <button type="button" className="button button-primary topbar-import" onClick={openImport}><Plus size={16} /> <span>Import repository</span></button>
          </header>
        )}
        {compact && <button type="button" className="icon-button mobile-menu workspace-mobile-menu" aria-label="Open navigation" onClick={() => setMobileNav(true)}><Menu size={20} /></button>}
        <div className="shell-content"><ImportContext.Provider value={openImport}>{children}</ImportContext.Provider></div>
      </div>
      {showImport && <ImportDialog onClose={() => setShowImport(false)} onImport={(repository) => { setShowImport(false); navigate(`/repositories/${repository.id}`) }} />}
    </div>
  )
}
