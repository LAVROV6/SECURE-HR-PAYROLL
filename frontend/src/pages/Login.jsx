import { useState } from 'react'
import { Notice } from '../components/ui.jsx'

export default function Login({ api, onLoggedIn, themeButton }) {
  const [form, setForm] = useState({ username: '', password: '' })
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(false)

  const submit = async (e) => {
    e?.preventDefault()
    setBusy(true)
    setError(null)
    try {
      if (!form.username.trim() || !form.password) throw new Error('Enter your username and password.')
      const s = await api.login(form.username, form.password)
      onLoggedIn(s)
    } catch (err) {
      setError(err.message)
      setForm((f) => ({ ...f, password: '' }))
    } finally { setBusy(false) }
  }

  return (
    <div className="login-wrap"><main className="login">
      <div className="row" style={{ justifyContent: 'space-between', alignItems: 'center' }}>
        <h1>University HR &amp; Payroll</h1>{themeButton}
      </div>
      <p className="muted">Sign in with your username and password.
        Note: reloading the page signs you out (session keys are kept in memory only).</p>
      <Notice error={error} />
      <form onSubmit={submit}>
        <label className="field"><span>Username</span>
          <input autoFocus autoComplete="username" value={form.username}
            onChange={(e) => setForm({ ...form, username: e.target.value })} /></label>
        <label className="field"><span>Password</span>
          <input type="password" autoComplete="current-password" value={form.password}
            onChange={(e) => setForm({ ...form, password: e.target.value })} /></label>
        <button disabled={busy}>{busy ? 'Signing in…' : 'Sign in'}</button>
      </form>
    </main></div>
  )
}
