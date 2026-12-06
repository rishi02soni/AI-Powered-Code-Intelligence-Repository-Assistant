import '@fontsource-variable/inter'
import '@fontsource/jetbrains-mono/400.css'
import './styles.css'

import { LoaderCircle } from 'lucide-react'
import { lazy, StrictMode, Suspense, useCallback, useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter, Navigate, Route, Routes, useLocation, useParams, useSearchParams } from 'react-router-dom'
import { Brand } from './components/Brand'
import { SessionContext } from './hooks/useSession'
import { AppShell } from './layouts/AppShell'
import { AuthPage } from './pages/AuthPage'
import { Dashboard } from './pages/Dashboard'
import { Settings } from './pages/Settings'
import { api, savedSession, saveSession } from './services/api'
import type { Session } from './types/api'

const RepositoryWorkspace = lazy(() => import('./pages/RepositoryWorkspace'))
const demoAttemptKey = 'codeatlas.demo-attempted'

function LoadingScreen({ label }: { label: string }) {
  return <div className="loading-screen"><Brand /><span role="status"><LoaderCircle size={17} className="spin" /> {label}</span></div>
}

function RepositoryRoute() {
  const { id } = useParams<{ id: string }>()
  const [params] = useSearchParams()
  const tab = params.get('tab')
  if (!id) return <Navigate to="/repositories" replace />
  return (
    <AppShell compact>
      <Suspense fallback={<LoadingScreen label="Opening repository…" />}>
        <RepositoryWorkspace key={id} repositoryId={id} initialTab={tab === 'architecture' || tab === 'review' ? tab : undefined} />
      </Suspense>
    </AppShell>
  )
}

function CodeAtlas() {
  const [session, setSession] = useState(savedSession)
  const location = useLocation()
  const explicitAuth = location.pathname === '/login' || location.pathname === '/register'
  const bootstrapDemo = import.meta.env.VITE_DEMO_ENABLED === 'true'
    && !explicitAuth && !session && !sessionStorage.getItem(demoAttemptKey)
  const [demoSettled, setDemoSettled] = useState(false)

  const connect = useCallback((next: Session) => {
    saveSession(next)
    setSession(next)
  }, [])

  const signOut = useCallback(() => {
    saveSession(null)
    sessionStorage.setItem(demoAttemptKey, 'true')
    setSession(null)
  }, [])

  useEffect(() => {
    window.addEventListener('codeatlas:session-expired', signOut)
    return () => window.removeEventListener('codeatlas:session-expired', signOut)
  }, [signOut])

  useEffect(() => {
    if (!bootstrapDemo) return
    let cancelled = false
    void api.demo().then((next) => {
      if (!cancelled) connect(next)
    }).catch(() => {
      // The ordinary sign-in flow remains available if demo provisioning is unavailable.
    }).finally(() => {
      if (cancelled) return
      sessionStorage.setItem(demoAttemptKey, 'true')
      setDemoSettled(true)
    })
    return () => { cancelled = true }
  }, [bootstrapDemo, connect])

  if (bootstrapDemo && !demoSettled) return <LoadingScreen label="Preparing your workspace…" />
  return (
    <SessionContext.Provider value={{ session, connect, signOut }}>
      <Routes>
        <Route path="/login" element={<AuthPage key="login" />} />
        <Route path="/register" element={<AuthPage key="register" register />} />
        <Route path="/" element={session ? <AppShell><Dashboard key="overview" /></AppShell> : <Navigate to="/login" replace />} />
        <Route path="/repositories" element={session ? <AppShell><Dashboard key="repositories" listOnly /></AppShell> : <Navigate to="/login" replace />} />
        <Route path="/repositories/:id" element={session ? <RepositoryRoute /> : <Navigate to="/login" replace />} />
        <Route path="/settings" element={session ? <AppShell><Settings /></AppShell> : <Navigate to="/login" replace />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </SessionContext.Provider>
  )
}

const root = document.getElementById('root')
if (!root) throw new Error('CodeAtlas root element was not found')
createRoot(root).render(<StrictMode><BrowserRouter><CodeAtlas /></BrowserRouter></StrictMode>)
