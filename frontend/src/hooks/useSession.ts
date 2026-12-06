import { createContext, useContext } from 'react'
import type { Session } from '../types/api'

export interface SessionContextValue {
  session: Session | null
  connect: (session: Session) => void
  signOut: () => void
}

export const SessionContext = createContext<SessionContextValue | null>(null)

export function useSession() {
  const value = useContext(SessionContext)
  if (!value) throw new Error('useSession must be used within CodeAtlas')
  return value
}
