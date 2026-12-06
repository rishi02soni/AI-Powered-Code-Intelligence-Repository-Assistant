import { ArrowRight, Eye, EyeOff, LoaderCircle } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { Link, Navigate, useNavigate } from 'react-router-dom'
import { Brand } from '../components/Brand'
import { WorkspaceMap } from '../components/WorkspaceMap'
import { useSession } from '../hooks/useSession'
import { api } from '../services/api'

export function AuthPage({ register = false }: { register?: boolean }) {
  const { session, connect } = useSession()
  const navigate = useNavigate()
  const [revealPassword, setRevealPassword] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  if (session) return <Navigate to="/" replace />

  async function authenticate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy) return
    const data = new FormData(event.currentTarget)
    const credentials = {
      email: String(data.get('email') ?? '').trim(),
      password: String(data.get('password') ?? ''),
    }
    setBusy(true)
    setError('')
    try {
      const account = register
        ? await api.register({ ...credentials, name: String(data.get('name') ?? '').trim() || undefined })
        : await api.login(credentials)
      connect(account)
      navigate('/', { replace: true })
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Unable to sign in.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <main className="auth-page">
      <div className="auth-visual">
        <Brand />
        <WorkspaceMap />
        <div className="auth-visual-copy">
          <h2>Make sense of unfamiliar code.</h2>
          <p>Browse files, trace connections, and follow every AI answer back to its source.</p>
        </div>
      </div>
      <div className="auth-main">
        <div className="mobile-auth-brand"><Brand /></div>
        <div className="auth-content">
          <h1>{register ? 'Create your workspace' : 'Sign in to CodeAtlas'}</h1>
          <p>{register ? 'Start with a GitHub repository or a ZIP archive.' : 'Access your repositories and conversations.'}</p>
          <form className="form-stack auth-form" onSubmit={authenticate}>
            {register && <label className="field">Name<span className="field-hint">Optional</span><input name="name" maxLength={120} autoComplete="name" placeholder="Ada Lovelace" /></label>}
            <label className="field">Email<input name="email" type="email" required autoComplete="email" placeholder="you@example.com" /></label>
            <label className="field">
              Password
              <div className="password-field">
                <input name="password" type={revealPassword ? 'text' : 'password'} required minLength={register ? 8 : undefined} maxLength={128} autoComplete={register ? 'new-password' : 'current-password'} placeholder={register ? 'At least 8 characters' : 'Enter your password'} />
                <button type="button" className="icon-button" onClick={() => setRevealPassword((visible) => !visible)} aria-label={revealPassword ? 'Hide password' : 'Show password'}>
                  {revealPassword ? <EyeOff size={17} /> : <Eye size={17} />}
                </button>
              </div>
            </label>
            {error && <p className="form-error" role="alert">{error}</p>}
            <button type="submit" className="button button-primary auth-submit" disabled={busy}>
              {busy && <LoaderCircle size={17} className="spin" />}
              {busy ? 'Please wait…' : register ? 'Create account' : 'Sign in'}
              {!busy && <ArrowRight size={16} />}
            </button>
          </form>
          <p className="auth-switch">
            {register ? 'Already have an account? ' : 'New to CodeAtlas? '}
            <Link to={register ? '/login' : '/register'}>{register ? 'Sign in' : 'Create an account'}</Link>
          </p>
        </div>
      </div>
    </main>
  )
}
