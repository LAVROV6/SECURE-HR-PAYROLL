import { useState } from 'react'
import EmployeePicker, { useEmployees } from '../components/EmployeePicker.jsx'
import History from '../components/History.jsx'
import { Card, ConfirmButton, Field, Notice, Pager, Table, useAction, useLoad } from '../components/ui.jsx'

const LIMIT = 25
const BADGE = { PENDING: 'warn', APPROVED: 'ok', REJECTED: 'err', CANCELLED: '' }
export const LeaveBadge = ({ s }) => <span className={`badge ${BADGE[s] || ''}`}>{s}</span>
const year = new Date().getFullYear()

export function weekdays(a, b) {
  if (!a || !b || b < a) return 0
  let n = 0
  for (let d = new Date(`${a}T00:00:00`); d <= new Date(`${b}T00:00:00`); d.setDate(d.getDate() + 1)) n += d.getDay() % 6 !== 0
  return n
}

export function BalanceTable({ rows, loading }) {
  return (
    <Table loading={loading} rows={(rows || []).map((b) => ({ ...b, id: b.leave_type_id }))} empty="No leave types." columns={[
      { key: 'name', label: 'Leave type' }, { label: 'Entitlement', num: true, render: (b) => b.entitlement ?? 'unlimited' },
      { key: 'used', label: 'Taken', num: true }, { key: 'pending', label: 'Pending', num: true },
      { label: 'Available', num: true, render: (b) => (b.available == null ? '–' : <b>{b.available}</b>) },
      { label: 'Paid', render: (b) => (b.paid ? 'yes' : 'no') }]} />
  )
}

// Request form shared with the employee portal (employeeId omitted there).
export function LeaveRequestForm({ api, types, balances, employeeId, path = '/leave/requests', onDone }) {
  const blank = { leave_type_id: '', start_date: '', end_date: '', reason: '' }
  const [f, setF] = useState(blank)
  const [msg, act] = useAction()
  const [err, setErr] = useState(null)
  const days = weekdays(f.start_date, f.end_date)
  const bal = (balances || []).find((b) => String(b.leave_type_id) === String(f.leave_type_id))
  const submit = async (e) => {
    e.preventDefault()
    setErr(null)
    if (path === '/leave/requests' && !employeeId) return setErr('Choose an employee.')
    if (!f.leave_type_id) return setErr('Choose a leave type.')
    if (!f.start_date || !f.end_date) return setErr('Start and end dates are required.')
    if (f.end_date < f.start_date) return setErr('End date must not be before the start date.')
    if (f.start_date.slice(0, 4) !== f.end_date.slice(0, 4)) return setErr('A request cannot cross a calendar year: split it in two.')
    if (days === 0) return setErr('The range has no working days.')
    if (bal && bal.available != null && days > Number(bal.available)) return setErr(`Only ${bal.available} day(s) of ${bal.name} available.`)
    const body = { leave_type_id: Number(f.leave_type_id), start_date: f.start_date, end_date: f.end_date,
      ...(employeeId ? { employee_id: employeeId } : {}), ...(f.reason.trim() ? { reason: f.reason.trim() } : {}) }
    if (await act(() => api.post(path, body), `Leave request submitted (${days} working day${days === 1 ? '' : 's'}); awaiting approval`)) { setF(blank); onDone?.() }
  }
  return (
    <form onSubmit={submit} noValidate>
      <div className="row wrap">
        <Field label="Leave type *"><select value={f.leave_type_id} onChange={(e) => setF({ ...f, leave_type_id: e.target.value })}>
          <option value="">Select…</option>{(types || []).filter((t) => t.is_active !== false).map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}</select></Field>
        <Field label="From *"><input type="date" value={f.start_date} onChange={(e) => setF({ ...f, start_date: e.target.value })} /></Field>
        <Field label="To *"><input type="date" min={f.start_date} value={f.end_date} onChange={(e) => setF({ ...f, end_date: e.target.value })} /></Field>
        <Field label="Reason"><input value={f.reason} maxLength={300} onChange={(e) => setF({ ...f, reason: e.target.value })} /></Field>
        <button disabled={msg.busy}>Submit request</button>
      </div>
      {days > 0 && <p className="muted small">{days} working day{days === 1 ? '' : 's'}{bal && bal.available != null ? ` · ${bal.available} available` : ''}</p>}
      <Notice error={err || msg.error} ok={!err && msg.ok} />
    </form>
  )
}

function Requests({ api }) {
  const emps = useEmployees(api)
  const types = useLoad(() => api.get('/leave/types'))
  const [status, setStatus] = useState('')
  const [empF, setEmpF] = useState(null)
  const [offset, setOffset] = useState(0)
  const qs = new URLSearchParams({ limit: LIMIT, offset, ...(status ? { status } : {}), ...(empF ? { employee_id: empF } : {}) })
  const list = useLoad(() => api.get(`/leave/requests?${qs}`), [qs.toString()])
  const [emp, setEmp] = useState(null)
  const bal = useLoad(() => (emp ? api.get(`/leave/balances?employee_id=${emp}`) : Promise.resolve(null)), [emp])
  const [hist, setHist] = useState(null)
  const [reject, setReject] = useState(null)
  const [msg, act] = useAction()
  const decide = async (path, body, text) => { if (await act(() => api.post(path, body), text)) { setReject(null); list.reload(); bal.reload() } }
  return (
    <>
      {api.can('leave:manage') && (
        <Card title="Request leave on behalf of an employee">
          <EmployeePicker employees={emps.data} value={emp} onChange={setEmp} />
          {emp && <BalanceTable rows={bal.data} loading={bal.loading} />}
          <LeaveRequestForm api={api} types={types.data} balances={bal.data} employeeId={emp} onDone={() => { list.reload(); bal.reload() }} />
        </Card>
      )}
      <Notice {...msg} />
      {reject && (
        <Card title={`Reject leave of ${reject.employee}`}>
          <form className="row wrap" onSubmit={(e) => { e.preventDefault(); if (reject.comment.trim().length >= 3) decide(`/leave/requests/${reject.id}/reject`, { comment: reject.comment.trim() }, 'Leave request rejected') }}>
            <Field label="Reason * (min 3 characters)"><input value={reject.comment} maxLength={500} onChange={(e) => setReject({ ...reject, comment: e.target.value })} /></Field>
            <button className="danger" disabled={reject.comment.trim().length < 3 || msg.busy}>Reject</button>
            <button type="button" className="link" onClick={() => setReject(null)}>Cancel</button>
          </form>
        </Card>)}
      <Card title="Leave requests">
        <div className="toolbar">
          <Field label="Status"><select value={status} onChange={(e) => { setStatus(e.target.value); setOffset(0) }}>
            <option value="">any</option>{Object.keys(BADGE).map((s) => <option key={s}>{s}</option>)}</select></Field>
          <EmployeePicker employees={emps.data} value={empF} onChange={(v) => { setEmpF(v); setOffset(0) }} />
        </div>
        <Notice error={list.error} />
        <Table loading={list.loading} rows={list.data?.items} empty="No leave requests." columns={[
          { key: 'employee', label: 'Employee' }, { key: 'leave_type', label: 'Type' },
          { key: 'start_date', label: 'From' }, { key: 'end_date', label: 'To' }, { key: 'days', label: 'Days', num: true },
          { label: 'Status', render: (r) => <LeaveBadge s={r.status} /> }, { key: 'reason', label: 'Reason' },
          { key: 'decision_comment', label: 'Decision note' },
          { label: '', render: (r) => (<>
            {r.status === 'PENDING' && api.can('leave:approve') && r.requested_by !== api.userId && <>
              <button className="small" disabled={msg.busy} onClick={() => decide(`/leave/requests/${r.id}/approve`, {}, `Leave of ${r.employee} approved`)}>Approve</button>
              <button className="small ghost" onClick={() => setReject({ id: r.id, employee: r.employee, comment: '' })}>Reject</button></>}
            {(r.status === 'PENDING' || r.status === 'APPROVED') && api.can('leave:manage') &&
              <ConfirmButton onConfirm={() => decide(`/leave/requests/${r.id}/cancel`, {}, 'Leave request cancelled')}>Cancel</ConfirmButton>}
            <button className="small ghost" onClick={() => setHist(r)}>History</button></>) }]} />
        <Pager total={list.data?.total} limit={LIMIT} offset={offset} onChange={setOffset} />
      </Card>
      {hist && <History api={api} path={`/leave/requests/${hist.id}/history`} title={`Leave #${hist.id} · ${hist.employee}`} onClose={() => setHist(null)} />}
    </>
  )
}

function Balances({ api }) {
  const emps = useEmployees(api)
  const types = useLoad(() => api.get('/leave/types'))
  const [emp, setEmp] = useState(null)
  const [y, setY] = useState(year)
  const bal = useLoad(() => (emp ? api.get(`/leave/balances?employee_id=${emp}&year=${y}`) : Promise.resolve(null)), [emp, y])
  const [alloc, setAlloc] = useState({ leave_type_id: '', days: '', note: '' })
  const [msg, act] = useAction()
  const save = async (e) => {
    e.preventDefault()
    if (await act(() => api.put('/leave/allocations', { employee_id: emp, year: Number(y), leave_type_id: Number(alloc.leave_type_id), days: alloc.days, ...(alloc.note ? { note: alloc.note } : {}) }), 'Entitlement saved')) { setAlloc({ leave_type_id: '', days: '', note: '' }); bal.reload() }
  }
  return (
    <Card title="Leave balances and entitlements">
      <div className="toolbar">
        <EmployeePicker employees={emps.data} value={emp} onChange={setEmp} />
        <Field label="Year"><input type="number" min="2000" max="2100" value={y} onChange={(e) => setY(e.target.value)} /></Field>
      </div>
      <Notice error={bal.error} />
      {emp && <BalanceTable rows={bal.data} loading={bal.loading} />}
      {emp && api.can('leave:manage') && (
        <form className="row wrap" onSubmit={save}>
          <Field label="Override entitlement for"><select required value={alloc.leave_type_id} onChange={(e) => setAlloc({ ...alloc, leave_type_id: e.target.value })}>
            <option value="">Select…</option>{(types.data || []).filter((t) => t.requires_balance).map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}</select></Field>
          <Field label="Days"><input required type="number" min="0" max="365" step="0.5" value={alloc.days} onChange={(e) => setAlloc({ ...alloc, days: e.target.value })} /></Field>
          <Field label="Note"><input value={alloc.note} maxLength={200} onChange={(e) => setAlloc({ ...alloc, note: e.target.value })} /></Field>
          <button disabled={msg.busy}>Save entitlement</button>
        </form>)}
      <Notice {...msg} />
    </Card>
  )
}

function Types({ api }) {
  const types = useLoad(() => api.get('/leave/types'))
  const blank = { code: '', name: '', annual_days: '', requires_balance: true, paid: true }
  const [f, setF] = useState(blank)
  const [msg, act] = useAction()
  const patch = async (t, body, text) => { if (await act(() => api.patch(`/leave/types/${t.id}`, body), text)) types.reload() }
  const add = async (e) => {
    e.preventDefault()
    if (await act(() => api.post('/leave/types', { ...f, code: f.code.trim().toUpperCase(), name: f.name.trim(), annual_days: f.annual_days || '0' }), 'Leave type added')) { setF(blank); types.reload() }
  }
  const manage = api.can('leave_type:manage')
  return (
    <Card title="Leave types">
      {manage && (
        <form className="row wrap" onSubmit={add}>
          <Field label="Code"><input required pattern="[A-Za-z0-9_]{2,20}" value={f.code} onChange={(e) => setF({ ...f, code: e.target.value })} /></Field>
          <Field label="Name"><input required minLength={2} value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
          <Field label="Days per year"><input type="number" min="0" max="365" step="0.5" value={f.annual_days} onChange={(e) => setF({ ...f, annual_days: e.target.value })} /></Field>
          <label className="field"><span>Limited by balance</span><input type="checkbox" checked={f.requires_balance} onChange={(e) => setF({ ...f, requires_balance: e.target.checked })} /></label>
          <label className="field"><span>Paid</span><input type="checkbox" checked={f.paid} onChange={(e) => setF({ ...f, paid: e.target.checked })} /></label>
          <button disabled={msg.busy}>Add type</button>
        </form>)}
      <Notice {...msg} error={msg.error || types.error} />
      <Table loading={types.loading} rows={types.data} columns={[
        { key: 'code', label: 'Code' }, { key: 'name', label: 'Name' },
        { label: 'Days / year', num: true, render: (t) => (t.requires_balance ? t.annual_days : 'unlimited') },
        { label: 'Paid', render: (t) => (t.paid ? 'yes' : 'no') },
        { label: 'Status', render: (t) => (t.is_active ? 'active' : 'inactive') },
        ...(manage ? [{ label: '', render: (t) => <button className="small ghost" onClick={() => patch(t, { is_active: !t.is_active }, t.is_active ? `${t.name} deactivated` : `${t.name} activated`)}>{t.is_active ? 'Deactivate' : 'Activate'}</button> }] : [])]} />
    </Card>
  )
}

export default function Leave({ api }) {
  const [view, setView] = useState('Requests')
  const views = { Requests, Balances, 'Leave types': Types }
  const Body = views[view]
  return (
    <>
      <div className="toolbar" role="tablist" style={{ marginBottom: '1rem' }}>
        {Object.keys(views).map((v) => <button key={v} role="tab" aria-selected={v === view} className={`small ${v === view ? '' : 'ghost'}`} onClick={() => setView(v)}>{v}</button>)}
      </div>
      <Body api={api} />
    </>
  )
}
