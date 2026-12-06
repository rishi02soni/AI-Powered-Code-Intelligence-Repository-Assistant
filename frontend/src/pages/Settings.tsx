import { ArrowRightFromLine, CircleUserRound, ShieldCheck } from 'lucide-react'
import { useNavigate } from 'react-router-dom'
import { useSession } from '../hooks/useSession'
import { displayName, initials, isDemoAccount } from '../utils/format'

export function Settings() {
  const { session, signOut } = useSession()
  const navigate = useNavigate()
  if (!session) return null
  const { user } = session
  const name = displayName(user)
  const demo = isDemoAccount(user.email)

  return (
    <main className="page-container settings-page">
      <div className="page-heading"><div><h1>Settings</h1><p>Review your account and manage this session.</p></div></div>
      <section className="settings-panel" aria-labelledby="profile-title">
        <div className="section-heading"><div><h2 id="profile-title">Profile</h2><p>Your CodeAtlas account.</p></div><CircleUserRound size={20} /></div>
        <div className="settings-profile"><span className="avatar avatar-large">{initials(name)}</span><div><strong>{name}</strong><span>{demo ? 'Demo account' : user.email}</span></div></div>
        {demo && <p className="settings-note">This browser session has its own demo workspace. Sign out to create a personal account.</p>}
      </section>
      <section className="settings-panel" aria-labelledby="session-title">
        <div className="section-heading"><div><h2 id="session-title">Session</h2><p>Sign out of this browser.</p></div><ShieldCheck size={20} /></div>
        <button type="button" className="button button-secondary" onClick={() => { signOut(); navigate('/login') }}><ArrowRightFromLine size={16} /> Sign out</button>
      </section>
    </main>
  )
}
