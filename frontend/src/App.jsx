import { useEffect, useMemo, useState } from 'react'
import { ApiClient } from './lib/api.js'
import Login, { ChangePassword } from './pages/Login.jsx'
import { sections as adminSections } from './pages/Admin.jsx'
import { sections as hrSections } from './pages/HR.jsx'
import { sections as financeSections } from './pages/Finance.jsx'
import { sections as portalSections } from './pages/Portal.jsx'

const DASHBOARDS = {
  ADMIN: { title: 'Administration', sections: adminSections },
  HR_OFFICER: { title: 'Human Resources', sections: hrSections },
  FINANCE_OFFICER: { title: 'Finance', sections: financeSections },
  EMPLOYEE: { title: 'Employee portal', sections: portalSections },
}

const THEMES = ['system', 'light', 'dark']
function useTheme() {
  const [theme, setTheme] = useState(() => { try { return localStorage.getItem('theme') || 'system' } catch { return 'system' } })
  useEffect(() => {
    const root = document.documentElement
    if (theme === 'system') delete root.dataset.theme
    else root.dataset.theme = theme
    try { localStorage.setItem('theme', theme) } catch { /* private mode */ }
  }, [theme])
  return [theme, () => setTheme(THEMES[(THEMES.indexOf(theme) + 1) % THEMES.length])]
}

export function ThemeButton({ theme, next }) {
  return <button type="button" className="small ghost" onClick={next} title="Switch colour theme" aria-label={`Theme: ${theme}`}>
    {theme === 'dark' ? '☾ Dark' : theme === 'light' ? '☀ Light' : '◐ System'}</button>
}

export default function App() {
  const [user, setUser] = useState(null)
  const [theme, nextTheme] = useTheme()
  const [active, setActive] = useState(null)
  const [menu, setMenu] = useState(false)
  const api = useMemo(() => new ApiClient(import.meta.env.VITE_API_BASE || '', {
    pinSha256: import.meta.env.VITE_SERVER_KEY_SHA256 || '',
    onSessionLost: () => setUser(null),
  }), [])

  if (!user) return <Login api={api} onLoggedIn={(u) => { setActive(null); setUser(u) }} themeButton={<ThemeButton theme={theme} next={nextTheme} />} />
  if (user.mustChangePassword) return <ChangePassword api={api} onChanged={() => setUser({ ...user, mustChangePassword: false })} />
  const d = DASHBOARDS[user.role]
  const secs = d ? d.sections(api) : {}
  const names = Object.keys(secs)
  const current = names.includes(active) ? active : names[0]
  const Body = secs[current]
  const go = (n) => { setActive(n); setMenu(false); window.scrollTo(0, 0) }
  return (
    <div className="app">
      <aside className={`sidebar${menu ? ' open' : ''}`} onClick={(e) => { if (e.target === e.currentTarget) setMenu(false) }}>
        <div className="brand"><span className="logo">HR</span><div>University HR<small>{d ? d.title : ''}</small></div></div>
        <nav className="tabs" aria-label="Sections">
          {names.map((n) => <button key={n} className={n === current ? 'active' : ''} aria-current={n === current ? 'page' : undefined} onClick={() => go(n)}>{n}</button>)}
        </nav>
      </aside>
      <div className="main">
        <header className="topbar">
          <div className="row" style={{ alignItems: 'center' }}>
            <button type="button" className="small ghost menu-btn" aria-label="Open menu" onClick={() => setMenu(true)}>☰</button>
            <h1>{current || (d ? d.title : 'No dashboard for this role')}</h1>
          </div>
          <div className="who">
            <ThemeButton theme={theme} next={nextTheme} />
            <span>{user.username ? `${user.username} · ` : ''}{user.role.replaceAll('_', ' ').toLowerCase()}</span>
            <button className="small" onClick={async () => { await api.logout(); setUser(null) }}>Sign out</button>
          </div>
        </header>
        <main className="content">{Body ? <Body api={api} go={go} /> : <p>Your account has no dashboard.</p>}</main>
      </div>
    </div>
  )
}
