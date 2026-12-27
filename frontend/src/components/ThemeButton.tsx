import { useState } from 'react'
import { MoonIcon, SunIcon } from '../ui/Icons'

/** Dark or light, at the end of every app bar. Remembered in this browser; index.html puts it back on a reload. */
export function ThemeButton() {
  const [dark, setDark] = useState(() => document.documentElement.dataset.theme === 'dark')
  const label = dark ? 'Light mode' : 'Dark mode'
  const toggle = () => {
    const theme = dark ? 'light' : 'dark'
    document.documentElement.dataset.theme = theme
    setDark(!dark)
    try {
      localStorage.setItem('prosper.theme', theme)
    } catch {
      // Private mode: it lasts for this visit.
    }
  }
  return (
    <button className="hist-btn" aria-label={label} title={label} onClick={toggle}>
      {dark ? <SunIcon /> : <MoonIcon />}
    </button>
  )
}
