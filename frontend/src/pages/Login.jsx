import { useEffect, useRef, useState } from 'react'
import QRCode from 'qrcode'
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

// Step 2 of sign-in: the second factor. On the first sign-in it also enrols the authenticator app.
function SecondFactor({ api, step, onLoggedIn, onCancel }) {
  const [setup, setSetup] = useState(null)
  const [qr, setQr] = useState(null)
  const [code, setCode] = useState('')
  const [useRecovery, setUseRecovery] = useState(false)
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(false)
  const [codes, setCodes] = useState(null)
  const started = useRef(false)

  useEffect(() => {
    if (step.mfaEnrolled || started.current) return
    started.current = true
    api.mfaSetup(step.mfaToken).then((s) => {
      setSetup(s)
      QRCode.toDataURL(s.otpauth_uri, { margin: 1, width: 200 }).then(setQr).catch(() => {})
    }).catch((err) => setError(err.message))
  }, [api, step])

  const submit = async (e) => {
    e.preventDefault()
    setBusy(true); setError(null)
    try {
      const value = code.trim()
      if (!value) throw new Error(useRecovery ? 'Enter a recovery code.' : 'Enter the 6-digit code from your authenticator app.')
      const s = await api.mfaVerify(step.mfaToken, useRecovery ? { recoveryCode: value } : { code: value })
      if (s.recoveryCodes) setCodes({ list: s.recoveryCodes, session: s })
      else onLoggedIn(s)
    } catch (err) {
      setError(err.message)
      setCode('')
    } finally { setBusy(false) }
  }

  if (codes) return (<>
    <h2>Save your recovery codes</h2>
    <p>Two-factor authentication is now on. If you lose your phone, each of these codes lets you sign in
      <b> once</b>. They are shown only now; the server keeps only their hashes.</p>
    <pre className="recovery-codes" data-testid="recovery-codes">{codes.list.join('\n')}</pre>
    <button onClick={() => onLoggedIn(codes.session)}>I have saved them, continue</button>
  </>)

  return (<>
    {!step.mfaEnrolled && (<>
      <h2>Set up two-factor authentication</h2>
      <p>Every account needs a second factor. Scan this QR code with an authenticator app
        (Google Authenticator, Microsoft Authenticator, FreeOTP, …), then type the 6-digit code it shows.</p>
      {qr && <img src={qr} alt="QR code for the authenticator app" width="200" height="200" />}
      {setup && (<p className="muted small">Or enter this key by hand (time-based, 6 digits, 30 s):<br />
        <code data-testid="totp-secret" style={{ userSelect: 'all', wordBreak: 'break-all' }}>{setup.secret}</code></p>)}
    </>)}
    {step.mfaEnrolled && (<p className="muted">{useRecovery
      ? 'Enter one of your recovery codes. Each works only once.'
      : 'Enter the 6-digit code from your authenticator app.'}</p>)}
    <Notice error={error} />
    <form onSubmit={submit}>
      <label className="field"><span>{useRecovery ? 'Recovery code' : 'Authentication code'}</span>
        <input autoFocus autoComplete="one-time-code" inputMode={useRecovery ? 'text' : 'numeric'}
          maxLength={useRecovery ? 32 : 6} value={code} onChange={(e) => setCode(e.target.value)} /></label>
      <button disabled={busy || (!step.mfaEnrolled && !setup)}>{busy ? 'Checking…' : 'Verify'}</button>
    </form>
    <div className="row">
      {step.mfaEnrolled && (<button type="button" className="link" onClick={() => { setUseRecovery(!useRecovery); setCode(''); setError(null) }}>
        {useRecovery ? 'Use the authenticator app instead' : 'Lost your phone? Use a recovery code'}</button>)}
      <button type="button" className="link" onClick={onCancel}>Cancel</button>
    </div>
  </>)
}

export default function Login({ api, onLoggedIn, themeButton }) {
  const [form, setForm] = useState({ username: '', password: '' })
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(false)
  const [forgot, setForgot] = useState(false)
  const [step, setStep] = useState(null) // set once the password is accepted: second factor next

  const submit = async (e) => {
    e?.preventDefault()
    setBusy(true)
    setError(null)
    try {
      if (!form.username.trim() || !form.password) throw new Error('Enter your username and password.')
      setStep(await api.login(form.username, form.password))
    } catch (err) {
      setError(err.message)
    } finally {
      setForm((f) => ({ ...f, password: '' }))
      setBusy(false)
    }
  }

  return (
    <div className="login-wrap"><main className="login">
      <div className="row" style={{ justifyContent: 'space-between', alignItems: 'center' }}>
        <h1>University HR &amp; Payroll</h1>{themeButton}
      </div>
      {step ? <SecondFactor api={api} step={step} onLoggedIn={onLoggedIn} onCancel={() => setStep(null)} />
        : forgot ? <ForgotPassword api={api} onDone={(u) => { setForgot(false); if (u) setForm({ username: u, password: '' }) }} /> : (<>
        <p className="muted">Sign in with your username and password, then a code from your authenticator app.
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
