import { Children, cloneElement, isValidElement, useCallback, useEffect, useId, useRef, useState } from 'react'

// Loads data from the API. Keeps the previous data visible while reloading.
export function useLoad(fn, deps = []) {
  const [state, setState] = useState({ data: null, error: null, loading: true })
  const run = useCallback(async () => {
    setState((s) => ({ ...s, loading: true }))
    try {
      setState({ data: await fn(), error: null, loading: false })
    } catch (e) {
      setState({ data: null, error: e.message, loading: false })
    }
  }, deps) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { run() }, [run])
  return { ...state, reload: run }
}

// Runs one action at a time and remembers its success / error message.
export function useAction() {
  const [msg, setMsg] = useState({ ok: null, error: null, busy: false })
  const act = async (fn, okText = 'Saved') => {
    setMsg({ ok: null, error: null, busy: true })
    try {
      const r = await fn()
      setMsg({ ok: okText, error: null, busy: false })
      return r ?? true
    } catch (e) {
      setMsg({ ok: null, error: e.message, busy: false })
      return undefined
    }
  }
  return [msg, act]
}

export const Notice = ({ ok, error }) =>
  error ? <div className="notice error" role="alert">{error}</div>
    : ok ? <div className="notice ok" role="status">{ok}</div> : null

export const Spinner = ({ text = 'Loading…' }) => <p className="muted loading" aria-live="polite">{text}</p>

export function Table({ columns, rows, empty = 'No records.', loading = false }) {
  if (loading && (!rows || rows.length === 0)) return <Spinner />
  if (!rows || rows.length === 0) return <p className="muted">{empty}</p>
  return (
    <div className="table-wrap">
      {loading && <span className="muted small">Refreshing…</span>}
      <table>
        <thead><tr>{columns.map((c) => <th key={c.key || c.label} className={c.num ? 'num' : ''}>{c.label}</th>)}</tr></thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={r.id ?? i}>
              {columns.map((c) => <td key={c.key || c.label} className={c.num ? 'num' : ''}>{c.render ? c.render(r) : String(r[c.key] ?? '')}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

export const Tabs = ({ tabs, active, onChange }) => (
  <nav className="tabs">
    {tabs.map((t) => (
      <button key={t} className={t === active ? 'active' : ''} onClick={() => onChange(t)}>{t}</button>
    ))}
  </nav>
)

// The control is named by the label text ONLY (aria-labelledby). Without it, browsers build the name of a
// control wrapped in a <label> from the whole label, which for a <select> includes every option
// ("RoleADMINHR_OFFICER…"): screen readers announce all options as the field name.
export function Field({ label, children }) {
  const id = useId()
  let named = false
  const kids = Children.map(children, (c) => {
    if (named || !isValidElement(c) || c.props['aria-label'] || c.props['aria-labelledby']) return c
    named = true
    return cloneElement(c, { 'aria-labelledby': id })
  })
  return <label className="field"><span id={id}>{label}</span>{kids}</label>
}

export function Card({ title, children }) {
  return <section className="card">{title && <h3>{title}</h3>}{children}</section>
}

// Two-step button for risky actions: first click asks, second click within 4 s confirms.
export function ConfirmButton({ children, confirmText = 'Click again to confirm', onConfirm, disabled }) {
  const [armed, setArmed] = useState(false)
  const t = useRef(null)
  useEffect(() => () => clearTimeout(t.current), [])
  return (
    <button type="button" className={`small${armed ? ' danger' : ''}`} disabled={disabled}
      onClick={() => {
        if (!armed) { setArmed(true); t.current = setTimeout(() => setArmed(false), 4000); return }
        clearTimeout(t.current); setArmed(false); onConfirm()
      }}>
      {armed ? confirmText : children}
    </button>
  )
}

export const fmtMoney = (v) => (v == null ? '' : Number(v).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 }))

// Small client-side checks so users get instant feedback. The backend re-validates everything.
export const MONEY_RE = /^\d{1,12}(\.\d{1,2})?$/
export const PERIOD_RE = /^\d{4}-(0[1-9]|1[0-2])$/
export const currentPeriod = () => new Date().toISOString().slice(0, 7)

// Server-side pagination: shows "1–50 of 230" with previous / next.
export function Pager({ total, limit, offset, onChange }) {
  if (!total || total <= limit) return total ? <div className="pager">{total} record{total === 1 ? '' : 's'}</div> : null
  return (
    <div className="pager">
      <span>{offset + 1}–{Math.min(offset + limit, total)} of {total}</span>
      <button className="small ghost" disabled={offset === 0} onClick={() => onChange(Math.max(0, offset - limit))}>‹ Previous</button>
      <button className="small ghost" disabled={offset + limit >= total} onClick={() => onChange(offset + limit)}>Next ›</button>
    </div>
  )
}

export const today = () => new Date().toISOString().slice(0, 10)

// Mirrors backend security.password_problem (the server is the one that enforces it).
export const strongEnough = (pw) => pw.length >= 8 && pw.length <= 128 && /[a-z]/.test(pw) && /[A-Z]/.test(pw) && /\d/.test(pw)
export const PW_HINT = 'At least 8 characters, including an uppercase letter, a lowercase letter and a digit.'
