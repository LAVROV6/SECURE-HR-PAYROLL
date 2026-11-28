import { useState } from 'react'
import { Card, Field, MONEY_RE, Notice, Table, fmtMoney, useAction, useLoad } from '../components/ui.jsx'

const thisYear = new Date().getFullYear()
const BADGE = { OK: 'ok', WARNING: 'warn', OVER: 'err', NO_BUDGET: '' }
const LABEL = { OK: 'OK', WARNING: 'Warning', OVER: 'Over budget', NO_BUDGET: 'No budget' }
export const BudgetBadge = ({ s }) => <span className={`badge ${BADGE[s]}`}>{s === 'OVER' ? '▲ ' : s === 'WARNING' ? '! ' : ''}{LABEL[s]}</span>

function Meter({ pct, threshold, status }) {
  if (pct == null) return <span className="muted small">–</span>
  return (
    <div style={{ minWidth: 140 }}>
      <div className={`meter ${status === 'OVER' ? 'over' : status === 'WARNING' ? 'warn' : ''}`} role="meter" aria-valuenow={Number(pct)} aria-valuemin={0} aria-valuemax={100} aria-label={`${pct}% used`}>
        <span style={{ width: `${Math.min(100, Number(pct))}%` }} />
        {threshold && <i style={{ left: `${threshold}%` }} title={`alert at ${threshold}%`} />}
      </div>
      <span className="small muted">{pct}% used</span>
    </div>
  )
}

export function BudgetAlerts({ api }) {
  const a = useLoad(() => api.get('/budgets/alerts'))
  if (!a.data?.length) return null
  return (
    <div className="notice warn" role="alert">
      <b>Budget alerts:</b>{' '}
      {a.data.map((r) => `${r.department}: ${r.utilization_pct}% spent${r.projected_status !== r.status ? `, ${r.projected_pct}% including runs awaiting approval` : ''}`).join(' · ')}
    </div>
  )
}

export default function Budgets({ api }) {
  const [year, setYear] = useState(thisYear)
  const list = useLoad(() => api.get(`/budgets?year=${year}`), [year])
  const blank = { department_id: '', amount: '', alert_threshold_pct: '80', note: '' }
  const [f, setF] = useState(blank)
  const [msg, act] = useAction()
  const [err, setErr] = useState(null)
  const save = async (e) => {
    e.preventDefault()
    setErr(null)
    if (!f.department_id) return setErr('Choose a department.')
    if (!MONEY_RE.test(f.amount) || Number(f.amount) <= 0) return setErr('Budget must be a positive amount.')
    const t = Number(f.alert_threshold_pct)
    if (!(t >= 1 && t <= 100)) return setErr('Alert threshold must be 1–100 %.')
    if (await act(() => api.put('/budgets', { department_id: Number(f.department_id), year, amount: f.amount, alert_threshold_pct: t, ...(f.note ? { note: f.note } : {}) }), 'Budget saved')) { setF(blank); list.reload() }
  }
  const rows = list.data || []
  return (
    <>
      <div className="toolbar"><Field label="Year"><select value={year} onChange={(e) => setYear(Number(e.target.value))}>{[1, 0, -1, -2].map((d) => <option key={d}>{thisYear + d}</option>)}</select></Field></div>
      {api.can('budget:manage') && (
        <Card title={`Set a ${year} budget`}>
          <form className="row wrap" onSubmit={save} noValidate>
            <Field label="Department *"><select value={f.department_id} onChange={(e) => {
              const r = rows.find((x) => String(x.department_id) === e.target.value)
              setF({ ...f, department_id: e.target.value, amount: r?.budget || '', alert_threshold_pct: String(r?.alert_threshold_pct || 80) })
            }}><option value="">Select…</option>{rows.map((r) => <option key={r.department_id} value={r.department_id}>{r.department}</option>)}</select></Field>
            <Field label="Yearly payroll budget *"><input inputMode="decimal" value={f.amount} onChange={(e) => setF({ ...f, amount: e.target.value.trim() })} /></Field>
            <Field label="Alert at (%)"><input type="number" min="1" max="100" value={f.alert_threshold_pct} onChange={(e) => setF({ ...f, alert_threshold_pct: e.target.value })} /></Field>
            <Field label="Note"><input value={f.note} maxLength={200} onChange={(e) => setF({ ...f, note: e.target.value })} /></Field>
            <button disabled={msg.busy}>Save budget</button>
          </form>
        </Card>)}
      <Notice error={err || msg.error || list.error} ok={!err && msg.ok} />
      <Card title={`Budget utilization ${year}`}>
        <p className="muted small">Spent = gross pay of approved and processed runs (department at calculation time). Projected also counts runs awaiting approval. The marker on each bar is the alert threshold.</p>
        <Table loading={list.loading} rows={rows.map((r) => ({ ...r, id: r.department_id }))} empty="No departments." columns={[
          { key: 'department', label: 'Department' },
          { label: 'Budget', num: true, render: (r) => (r.budget ? fmtMoney(r.budget) : '–') },
          { label: 'Spent', num: true, render: (r) => fmtMoney(r.spent) },
          { label: 'Awaiting approval', num: true, render: (r) => fmtMoney(r.pending) },
          { label: 'Remaining', num: true, render: (r) => (r.remaining == null ? '–' : fmtMoney(r.remaining)) },
          { label: 'Utilization', render: (r) => <Meter pct={r.utilization_pct} threshold={r.alert_threshold_pct} status={r.status} /> },
          { label: 'Status', render: (r) => <BudgetBadge s={r.status} /> },
          { label: 'Projected', render: (r) => (r.projected_pct ? <span className="small">{r.projected_pct}% <BudgetBadge s={r.projected_status} /></span> : '–') }]} />
      </Card>
    </>
  )
}
