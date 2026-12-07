import { createContext, useContext, useState, useCallback, useEffect } from 'react'
import { api, setUnauthorizedHandler } from '../api/client'

const AuthContext = createContext(null)

function readStoredUser() {
  try {
    const stored = localStorage.getItem('act_user')
    return stored ? JSON.parse(stored) : null
  } catch {
    localStorage.removeItem('act_user')
    localStorage.removeItem('act_token')
    return null
  }
}

export function AuthProvider({ children }) {
  const [user, setUser] = useState(readStoredUser)

  // 401 в любом запросе → мягкий разлогин через состояние (без перезагрузки страницы)
  useEffect(() => {
    setUnauthorizedHandler(() => setUser(null))
    return () => setUnauthorizedHandler(null)
  }, [])

  const login = useCallback(async (username, password) => {
    const data = await api.login(username, password)
    const nextUser = { username: data.username, role: data.role, must_change_password: Boolean(data.must_change_password) }
    localStorage.setItem('act_token', data.token)
    localStorage.setItem('act_user', JSON.stringify(nextUser))
    setUser(nextUser)
  }, [])

  const logout = useCallback(() => {
    localStorage.removeItem('act_token')
    localStorage.removeItem('act_user')
    setUser(null)
  }, [])

  const clearMustChangePassword = useCallback(() => {
    setUser((prev) => {
      if (!prev?.must_change_password) return prev
      const next = { ...prev, must_change_password: false }
      localStorage.setItem('act_user', JSON.stringify(next))
      return next
    })
  }, [])

  return (
    <AuthContext.Provider value={{ user, login, logout, clearMustChangePassword }}>
      {children}
    </AuthContext.Provider>
  )
}

export function useAuth() {
  return useContext(AuthContext)
}
