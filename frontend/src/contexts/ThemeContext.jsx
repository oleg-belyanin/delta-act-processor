import { createContext, useContext, useEffect, useState } from 'react'

const ThemeContext = createContext({ theme: 'dark', density: 'normal', setTheme: () => {}, setDensity: () => {} })

export function ThemeProvider({ children }) {
  const [theme, setThemeState] = useState(() => localStorage.getItem('act_theme') || 'dark')
  const [density, setDensityState] = useState(() => localStorage.getItem('act_density') || 'normal')

  useEffect(() => {
    document.documentElement.dataset.theme = theme
    localStorage.setItem('act_theme', theme)
  }, [theme])

  useEffect(() => {
    document.documentElement.dataset.density = density
    localStorage.setItem('act_density', density)
  }, [density])

  const setTheme = (t) => setThemeState(t)
  const setDensity = (d) => setDensityState(d)

  return (
    <ThemeContext.Provider value={{ theme, density, setTheme, setDensity }}>
      {children}
    </ThemeContext.Provider>
  )
}

export function useTheme() {
  return useContext(ThemeContext)
}
