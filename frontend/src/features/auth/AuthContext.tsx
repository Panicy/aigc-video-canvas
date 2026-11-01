import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react'

import { api, tokens } from '@/api/client'
import type { TokenResponse, User } from '@/api/types'

type AuthState = {
  user: User | null
  booting: boolean
  login: (email: string, password: string) => Promise<void>
  register: (email: string, password: string, displayName: string) => Promise<void>
  logout: () => Promise<void>
}

const AuthContext = createContext<AuthState | null>(null)

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null)
  const [booting, setBooting] = useState(true)

  useEffect(() => {
    let alive = true
    const boot = async () => {
      if (!tokens.access) {
        setBooting(false)
        return
      }
      try {
        const me = await api.get<User>('/auth/me')
        if (alive) setUser(me)
      } catch {
        tokens.clear()
      } finally {
        if (alive) setBooting(false)
      }
    }
    void boot()
    return () => {
      alive = false
    }
  }, [])

  const apply = useCallback((data: TokenResponse) => {
    tokens.save(data.access_token, data.refresh_token)
    setUser(data.user)
  }, [])

  const login = useCallback(
    async (email: string, password: string) => {
      const data = await api.post<TokenResponse>('/auth/login', { email, password })
      apply(data)
    },
    [apply],
  )

  const register = useCallback(
    async (email: string, password: string, displayName: string) => {
      const data = await api.post<TokenResponse>('/auth/register', {
        email,
        password,
        display_name: displayName,
      })
      apply(data)
    },
    [apply],
  )

  const logout = useCallback(async () => {
    const rt = tokens.refresh
    if (rt) {
      try {
        await api.post('/auth/logout', { refresh_token: rt })
      } catch {
        /* 登出失败不影响本地清理 */
      }
    }
    tokens.clear()
    setUser(null)
  }, [])

  const value = useMemo<AuthState>(
    () => ({ user, booting, login, register, logout }),
    [user, booting, login, register, logout],
  )

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext)
  if (!ctx) throw new Error('useAuth 必须在 AuthProvider 内使用')
  return ctx
}
