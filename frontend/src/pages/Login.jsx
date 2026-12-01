import { useEffect, useState } from 'react'
import { Notice, PW_HINT, strongEnough } from '../components/ui.jsx'
import { checkReset, clearPending, loadPending, startReset } from '../lib/passwordReset.js'

const STATUS_TEXT = {
  PENDING: 'Still waiting for an administrator.',
  REJECTED: 'An administrator rejected this request. Contact them, or send a new request.',
  COLLECTED: 'This temporary password was already collected. Send a new request if you lost it.',
}

function ForgotPassword({ api, onDone }) {
  const [username, setUsername] = useState('')
  const [pending, setPending] = useState(null)
  const [temp, setTemp] = useState(null)
  const [msg, setMsg] = useState({})
  const [busy, setBusy] = useState(false)
  useEffect(() => { loadPending().then((p) => p && setPending(p)).catch(() => {}) }, [])

  const run = async (fn) => {
    setBusy(true); setMsg({})
    try { await fn() } catch (err) { setMsg({ error: err.message }) } finally { setBusy(false) }
  }
  const send = (e) => {
    e.preventDefault()
    run(async () => {
      if (!username.trim()) throw new Error('Enter your username.')
      setPending(await startReset(api, username.trim()))
    })
  }
  const check = () => run(async () => {
    const r = await checkReset(api, pending)
    if (r.status === 'APPROVED') { setTemp(r.password); await clearPending() } else setMsg({ ok: STATUS_TEXT[r.status] })
  })
  const restart = () => run(async () => { await clearPending(); setPending(null) })

  if (temp) return (<>
    <p>Your temporary password (decrypted in this browser with your private key):</p>
    <p><code style={{ fontSize: '1.2rem', userSelect: 'all' }}>{temp}</code></p>
    <p className="muted">Sign in with it now; you will be asked to choose a new password straight away.</p>
    <button onClick={() => onDone(pending.username)}>Back to sign in</button>
  </>)
  return (<>
    <Notice error={msg.error} ok={msg.ok} />
    {pending ? (<>
      <p>Reset request sent for <b>{pending.username}</b>. Read this key fingerprint to the administrator
        so they can confirm the request came from you:</p>
      <p><code style={{ wordBreak: 'break-all' }}>{pending.fingerprint.match(/.{1,4}/g).join(' ')}</code></p>
      <div className="row">
        <button disabled={busy} onClick={check}>{busy ? 'Checking…' : 'Check for my temporary password'}</button>
        <button type="button" className="link" disabled={busy} onClick={restart}>Start over</button>
      </div>
      <p className="muted small">Use this same browser: the key that decrypts the password never leaves it.</p>
    </>) : (
      <form onSubmit={send}>
        <label className="field"><span>Username</span>
          <input autoFocus autoComplete="username" value={username} onChange={(e) => setUsername(e.target.value)} /></label>
        <button disabled={busy}>{busy ? 'Sending…' : 'Request a password reset'}</button>
      </form>
    )}
    <button type="button" className="link" onClick={() => onDone()}>Back to sign in</button>
  </>)
}

export function ChangePassword({ api, onChanged }) {
  const [form, setForm] = useState({ current: '', next: '', again: '' })
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(false)
  const submit = async (e) => {
    e.preventDefault()
    setError(null)
    if (!strongEnough(form.next)) return setError(PW_HINT)
    if (form.next !== form.again) return setError('The new passwords do not match.')
    setBusy(true)
    try {
      await api.post('/auth/change-password', { current_password: form.current, new_password: form.next })
      onChanged()
    } catch (err) { setError(err.message) } finally { setBusy(false) }
  }
  const field = (k, label, ac) => (
    <label className="field"><span>{label}</span>
      <input type="password" autoComplete={ac} value={form[k]} onChange={(e) => setForm({ ...form, [k]: e.target.value })} /></label>)
  return (
    <div className="login-wrap"><main className="login">
      <h1>Choose a new password</h1>
      <p className="muted">You signed in with a temporary password. Set your own before continuing. {PW_HINT}</p>
      <Notice error={error} />
      <form onSubmit={submit} noValidate>
        {field('current', 'Temporary password', 'current-password')}
        {field('next', 'New password', 'new-password')}
        {field('again', 'New password again', 'new-password')}
        <button disabled={busy}>{busy ? 'Saving…' : 'Change password'}</button>
      </form>
    </main></div>
  )
}

export default function Login({ api, onLoggedIn, themeButton }) {
  const [form, setForm] = useState({ username: '', password: '' })
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(false)
  const [forgot, setForgot] = useState(false)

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
      {forgot ? <ForgotPassword api={api} onDone={(u) => { setForgot(false); if (u) setForm({ username: u, password: '' }) }} /> : (<>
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
        <button type="button" className="link" onClick={() => setForgot(true)}>Forgot password?</button>
      </>)}
    </main></div>
  )
}
