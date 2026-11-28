import { useState } from 'react'
import EmployeePicker, { useEmployees } from '../components/EmployeePicker.jsx'
import Payslip from '../components/Payslip.jsx'
import History, { Badge } from '../components/History.jsx'
import Approvals from '../components/Approvals.jsx'
import Reports, { Dashboard } from './Reports.jsx'
import Payments from './Payments.jsx'
import Budgets from './Budgets.jsx'
import {
  Card, ConfirmButton, Field, MONEY_RE, Notice, PERIOD_RE, Table, currentPeriod, fmtMoney, useAction, useLoad,
} from '../components/ui.jsx'

const FORMULA = 'gross = basic + allowances + bonuses + overtime;   net = gross − deductions'
const money = (key, label) => ({ label, num: true, render: (r) => fmtMoney(r[key]) })
const BREAKDOWN = [money('basic', 'Basic'), money('allowances', 'Allowances'), money('bonuses', 'Bonuses'),
  money('overtime', 'Overtime'), money('gross', 'Gross'), money('deductions', 'Deductions'), money('net', 'Net')]

function Employees({ api }) {
  const emps = useEmployees(api)
  return (
    <Card title="Employees (payroll view)">
      <p className="muted small">Finance sees bank accounts (decrypted for this role only) but not national ID, address or phone.</p>
      <Notice error={emps.error} />
      <Table loading={emps.loading} rows={emps.data} empty="No employees registered yet (HR registers them)." columns={[
        { key: 'employee_number', label: 'No.' }, { label: 'Name', render: (e) => `${e.first_name} ${e.last_name}` },
        { key: 'category', label: 'Category' }, { key: 'status', label: 'Status' },
        { label: 'Bank account', render: (e) => e.bank_account || '' }]} />
    </Card>
  )
}

function Rates({ api }) {
  const emps = useEmployees(api)
  const [emp, setEmp] = useState(null)
  const rates = useLoad(() => (emp ? api.get(`/employees/${emp}/salary-history`) : Promise.resolve([])), [emp])
  const blank = { amount: '', effective_from: '', reason: '' }
  const [form, setForm] = useState(blank)
  const [msg, act] = useAction()
  const [err, setErr] = useState(null)
  const [msgText, setMsgText] = useState(null)
  const [hist, setHist] = useState(null)
  const add = async (e) => {
    e.preventDefault()
    setErr(null); setMsgText(null)
    if (!MONEY_RE.test(form.amount) || Number(form.amount) <= 0) return setErr('Amount must be a positive number with at most 2 decimals, e.g. 4500.00')
    if (!form.effective_from) return setErr('Effective-from date is required.')
    const body = { amount: form.amount, effective_from: form.effective_from, ...(form.reason ? { reason: form.reason } : {}) }
    const r = await act(() => api.post(`/employees/${emp}/salary-rates`, body))
    if (r) { setForm(blank); rates.reload(); setMsgText(r.status === 'PENDING' ? 'Salary change submitted: it takes effect after a second Finance officer approves it' : 'Salary rate added and active') }
  }
  return (
    <Card title="Basic salary and salary history">
      <EmployeePicker employees={emps.data} value={emp} onChange={(v) => { setEmp(v); setErr(null) }} />
      {emp && api.can('salary_rate:create') && (
        <form className="row wrap" onSubmit={add} noValidate>
          <Field label="Monthly amount *"><input inputMode="decimal" placeholder="4500.00" value={form.amount} onChange={(e) => setForm({ ...form, amount: e.target.value.trim() })} /></Field>
          <Field label="Effective from *"><input type="date" value={form.effective_from} onChange={(e) => setForm({ ...form, effective_from: e.target.value })} /></Field>
          <Field label="Reason"><input value={form.reason} maxLength={200} onChange={(e) => setForm({ ...form, reason: e.target.value })} /></Field>
          <button disabled={msg.busy}>Add rate</button>
        </form>
      )}
      <Notice error={err || msg.error || rates.error} ok={!err && !msg.error && msgText} />
      {emp && <Table loading={rates.loading} rows={rates.data} empty="No salary rate yet: this employee is skipped by payroll runs." columns={[
        { label: 'Status', render: (r) => <Badge s={r.status} /> },
        money('amount', 'Monthly rate'), { key: 'effective_from', label: 'From' },
        { key: 'effective_to', label: 'To' },
        { label: 'Change', num: true, render: (r) => (r.change ? `${Number(r.change.amount) >= 0 ? '+' : ''}${fmtMoney(r.change.amount)} (${r.change.percent}%)` : '') },
        { key: 'reason', label: 'Reason' }, { key: 'changed_by', label: 'Requested by' },
        { label: '', render: (r) => <button className="small ghost" onClick={() => setHist(r)}>History</button> }]} />}
      {hist && <History api={api} path={`/salary-rates/${hist.id}/history`} title={`Salary change ${fmtMoney(hist.amount)} from ${hist.effective_from}`} onClose={() => setHist(null)} />}
    </Card>
  )
}

function PayItems({ api }) {
  const emps = useEmployees(api)
  const [emp, setEmp] = useState(null)
  const items = useLoad(() => (emp ? api.get(`/employees/${emp}/pay-items`) : Promise.resolve([])), [emp])
  const [form, setForm] = useState({ kind: 'ALLOWANCE', name: '', amount: '', hours: '', hourly_rate: '', period_label: '' })
  const [msg, act] = useAction()
  const [err, setErr] = useState(null)
  const ot = form.kind === 'OVERTIME'
  const otTotal = ot && MONEY_RE.test(form.hours) && MONEY_RE.test(form.hourly_rate) ? Number(form.hours) * Number(form.hourly_rate) : null
  const add = async (e) => {
    e.preventDefault()
    setErr(null)
    if (!form.name.trim()) return setErr('Name is required (e.g. Housing allowance).')
    if (ot) {
      if (!MONEY_RE.test(form.hours) || Number(form.hours) <= 0 || Number(form.hours) > 744) return setErr('Hours must be between 0 and 744.')
      if (!MONEY_RE.test(form.hourly_rate) || Number(form.hourly_rate) <= 0) return setErr('Hourly rate must be a positive amount.')
    } else if (!MONEY_RE.test(form.amount) || Number(form.amount) <= 0) return setErr('Amount must be a positive number with at most 2 decimals.')
    if (form.period_label && !PERIOD_RE.test(form.period_label)) return setErr('Period must look like 2026-11 (or be left blank for recurring).')
    const body = { kind: form.kind, name: form.name.trim(),
      ...(ot ? { hours: form.hours, hourly_rate: form.hourly_rate } : { amount: form.amount }),
      ...(form.period_label ? { period_label: form.period_label } : {}) }
    if (await act(() => api.post(`/employees/${emp}/pay-items`, body), `${form.kind.toLowerCase()} added`)) {
      setForm({ ...form, name: '', amount: '', hours: '', hourly_rate: '' }); items.reload()
    }
  }
  const remove = async (i) => { if (await act(() => api.del(`/pay-items/${i.id}`), `${i.kind.toLowerCase()} “${i.name}” deleted`)) items.reload() }
  return (
    <Card title="Allowances, bonuses, overtime and deductions">
      <p className="muted">Leave the period blank for a recurring item (every month), or enter a period such as {currentPeriod()} for a one-off.
        No tax or statutory rule is applied automatically: enter those as deductions.</p>
      <EmployeePicker employees={emps.data} value={emp} onChange={(v) => { setEmp(v); setErr(null) }} />
      {emp && api.can('pay_item:create') && (
        <form className="row wrap" onSubmit={add} noValidate>
          <Field label="Kind"><select value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value })}>
            {['ALLOWANCE', 'BONUS', 'OVERTIME', 'DEDUCTION'].map((k) => <option key={k}>{k}</option>)}</select></Field>
          <Field label="Name *"><input value={form.name} maxLength={100} onChange={(e) => setForm({ ...form, name: e.target.value })} /></Field>
          {ot ? (
            <>
              <Field label="Hours *"><input inputMode="decimal" value={form.hours} onChange={(e) => setForm({ ...form, hours: e.target.value.trim() })} /></Field>
              <Field label="Hourly rate *"><input inputMode="decimal" value={form.hourly_rate} onChange={(e) => setForm({ ...form, hourly_rate: e.target.value.trim() })} /></Field>
              <Field label="= Amount"><input readOnly value={otTotal == null ? '' : fmtMoney(otTotal)} /></Field>
              {api.can('attendance:read') && <button type="button" className="small secondary" onClick={async () => {
                const p = PERIOD_RE.test(form.period_label) ? form.period_label : currentPeriod()
                const rows = await act(() => api.get(`/attendance/summary?period=${p}`), `Overtime hours taken from attendance for ${p}`)
                if (rows) { const r = rows.find((x) => x.employee_id === emp); setForm({ ...form, period_label: p, hours: r ? String(r.overtime_hours) : '0', name: form.name || `Overtime ${p}` }) }
              }}>Use attendance hours</button>}
            </>
          ) : <Field label="Amount *"><input inputMode="decimal" value={form.amount} onChange={(e) => setForm({ ...form, amount: e.target.value.trim() })} /></Field>}
          <Field label="Period (YYYY-MM, optional)"><input placeholder={currentPeriod()} value={form.period_label} onChange={(e) => setForm({ ...form, period_label: e.target.value.trim() })} /></Field>
          <button disabled={msg.busy}>Add</button>
        </form>
      )}
      <Notice error={err || msg.error || items.error} ok={!err && msg.ok} />
      {emp && <Table loading={items.loading} rows={items.data} empty="No items for this employee." columns={[
        { key: 'kind', label: 'Kind' }, { key: 'name', label: 'Name' },
        { label: 'Hours × rate', render: (i) => (i.hours ? `${i.hours} × ${fmtMoney(i.hourly_rate)}` : '') },
        money('amount', 'Amount'), { label: 'Period', render: (i) => i.period_label || 'recurring' },
        ...(api.can('pay_item:delete') ? [{ label: '', render: (i) => <ConfirmButton onConfirm={() => remove(i)}>Delete</ConfirmButton> }] : []),
      ]} />}
    </Card>
  )
}

function RunRecords({ api, run, employees, onClose }) {
  const recs = useLoad(() => api.get(`/payroll/runs/${run.id}/records`), [run.id])
  const [slip, setSlip] = useState(null)
  const name = (id) => { const e = (employees || []).find((x) => x.id === id); return e ? `${e.employee_number} ${e.first_name} ${e.last_name}` : `#${id}` }
  const sum = (k) => (recs.data || []).reduce((a, r) => a + Number(r[k]), 0)
  const total = recs.data?.length ? [{ id: 'total', employee_id: null, ...Object.fromEntries(['basic', 'allowances', 'bonuses', 'overtime', 'gross', 'deductions', 'net'].map((k) => [k, sum(k)])) }] : []
  return (
    <Card title={`Run ${run.period_label} (#${run.id}, ${run.status}) – payslip lines`}>
      <p className="formula">{FORMULA}</p>
      <Notice error={recs.error} />
      <Table loading={recs.loading} rows={[...(recs.data || []), ...total]} empty="This run contains no employees (no one had a salary rate in the period)."
        columns={[{ label: 'Employee', render: (r) => (r.id === 'total' ? <b>Total</b> : name(r.employee_id)) }, ...BREAKDOWN,
          ...(api.can('payslip:read') ? [{ label: '', render: (r) => (r.id === 'total' ? null : <button className="small" onClick={() => setSlip(r.employee_id)}>Payslip</button>) }] : [])]} />
      <button className="small" onClick={onClose}>Close</button>
      {slip && <Payslip api={api} path={`/payroll/runs/${run.id}/payslips/${slip}`} onClose={() => setSlip(null)} />}
    </Card>
  )
}

function Runs({ api, onlyProcessed = false }) {
  const emps = useEmployees(api)
  const runs = useLoad(() => api.get('/payroll/runs'))
  const [form, setForm] = useState({ period_label: '', start_date: '', end_date: '' })
  const [key, setKey] = useState(() => crypto.randomUUID())
  const [sel, setSel] = useState(null)
  const [hist, setHist] = useState(null)
  const [rejecting, setRejecting] = useState(null)
  const [msg, act] = useAction()
  const [err, setErr] = useState(null)
  const setPeriod = (p) => {
    const next = { ...form, period_label: p }
    if (PERIOD_RE.test(p)) { // pre-fill the calendar month
      const [y, m] = p.split('-').map(Number)
      next.start_date = `${p}-01`
      next.end_date = `${p}-${String(new Date(y, m, 0).getDate()).padStart(2, '0')}`
    }
    setForm(next)
  }
  const create = async (e) => {
    e.preventDefault()
    setErr(null)
    if (!PERIOD_RE.test(form.period_label)) return setErr('Period must look like 2026-11.')
    if (!form.start_date || !form.end_date) return setErr('Start and end dates are required.')
    if (form.end_date < form.start_date) return setErr('End date must not be before the start date.')
    const r = await act(() => api.post('/payroll/runs', { ...form, idempotency_key: key }), 'Run calculated; it now needs approval by other Finance officer(s)')
    if (r) { setKey(crypto.randomUUID()); setForm({ period_label: '', start_date: '', end_date: '' }); setSel(r.id); runs.reload() }
  }
  const [budgetWarn, setBudgetWarn] = useState(null)
  const step = async (r, what, text) => {
    const res = await act(() => api.post(`/payroll/runs/${r.id}/${what}`), text)
    if (res) { runs.reload(); setBudgetWarn(res.budget_warnings?.length ? res.budget_warnings : null) }
  }
  const rows = (runs.data || []).filter((r) => !onlyProcessed || r.status === 'PROCESSED')
  const selected = rows.find((r) => r.id === sel)
  const who = (id) => (id ? (id === api.userId ? 'you' : `user ${id}`) : '')
  return (
    <>
      {!onlyProcessed && api.can('payroll_run:create') && (
        <Card title="Calculate a payroll run">
          <p className="muted">Calculation is atomic: either every employee's record is saved or none. Only ACTIVE employees with a salary rate are included.
            A run must be approved by a different Finance officer before it can be processed.</p>
          <p className="formula">{FORMULA}</p>
          <form className="row wrap" onSubmit={create} noValidate>
            <Field label="Period *"><input placeholder={currentPeriod()} value={form.period_label} onChange={(e) => setPeriod(e.target.value.trim())} /></Field>
            <Field label="Start *"><input type="date" value={form.start_date} onChange={(e) => setForm({ ...form, start_date: e.target.value })} /></Field>
            <Field label="End *"><input type="date" min={form.start_date} value={form.end_date} onChange={(e) => setForm({ ...form, end_date: e.target.value })} /></Field>
            <button disabled={msg.busy}>{msg.busy ? 'Calculating…' : 'Calculate'}</button>
          </form>
        </Card>
      )}
      <Notice error={err || msg.error || runs.error} ok={!err && msg.ok} />
      {budgetWarn && <div className="notice warn" role="alert">Budget: {budgetWarn.map((w) => `${w.department} is ${w.status === 'OVER' ? 'OVER budget' : 'past its alert threshold'} (${w.utilization_pct}% used)`).join(' · ')}</div>}
      <Card title={onlyProcessed ? 'Payment history (processed runs)' : 'Payroll runs'}>
        <Table loading={runs.loading} rows={rows} empty={onlyProcessed ? 'No processed runs yet.' : 'No runs yet.'} columns={[
          { key: 'period_label', label: 'Period' },
          { label: 'Status', render: (r) => <><Badge s={r.status} />{r.status === 'CALCULATED' && <span className="muted small"> approvals {r.approvals_done}/{r.approvals_required}</span>}</> },
          money('total_net', 'Total net'),
          { label: 'Created by', render: (r) => (r.created_by === api.userId ? 'you' : r.created_by_name) },
          { label: 'Last approver', render: (r) => (r.approved_by ? (r.approved_by === api.userId ? 'you' : r.approved_by_name) : '') },
          ...(onlyProcessed ? [{ label: 'Processed (UTC)', render: (r) => (r.processed_at || '').replace('T', ' ').slice(0, 16) }] : []),
          { label: '', render: (r) => (
            <>
              <button className="small" onClick={() => setSel(r.id)}>Records</button>
              <button className="small ghost" onClick={() => setHist(r)}>History</button>
              {!onlyProcessed && r.status === 'CALCULATED' && api.can('payroll_run:approve') && r.created_by !== api.userId && !r.approved_by_me && (
                <>
                  <button className="small" disabled={msg.busy} onClick={() => step(r, 'approve', r.approvals_done + 1 >= r.approvals_required ? 'Run approved' : `Approved at level ${r.approvals_done + 1}; another officer must approve level ${r.approvals_done + 2}`)}>Approve</button>
                  <button className="small ghost" onClick={() => setRejecting({ run: r, comment: '' })}>Reject</button>
                </>)}
              {!onlyProcessed && r.status === 'CALCULATED' && r.approved_by_me && <span className="muted small"> you approved level(s) </span>}
              {r.payments && <span className={`badge ${r.payments.paid === r.payments.count ? 'ok' : 'warn'}`}>{r.payments.paid}/{r.payments.count} paid</span>}
              {!onlyProcessed && r.status === 'CALCULATED' && r.created_by === api.userId &&
                <span className="muted small"> awaiting a second approver </span>}
              {!onlyProcessed && r.status === 'CALCULATED' && api.can('payroll_run:cancel') &&
                <ConfirmButton onConfirm={() => step(r, 'cancel', 'Run cancelled; the period can be recalculated')}>Cancel run</ConfirmButton>}
              {!onlyProcessed && r.status === 'APPROVED' && api.can('payroll_run:process') &&
                <ConfirmButton confirmText="Click again: mark as paid" onConfirm={() => step(r, 'process', 'Run processed (paid)')}>Process</ConfirmButton>}
            </>) },
        ]} />
      </Card>
      {rejecting && (
        <Card title={`Reject run ${rejecting.run.period_label}`}>
          <form className="row wrap" onSubmit={async (e) => { e.preventDefault(); if (rejecting.comment.trim().length < 3) return setErr('Give a reason (at least 3 characters).'); setErr(null); if (await act(() => api.post(`/payroll/runs/${rejecting.run.id}/reject`, { comment: rejecting.comment.trim() }), 'Run rejected; the period can be recalculated')) { setRejecting(null); runs.reload() } }}>
            <Field label="Reason *"><input value={rejecting.comment} maxLength={500} onChange={(e) => setRejecting({ ...rejecting, comment: e.target.value })} /></Field>
            <button className="danger" disabled={msg.busy}>Reject run</button>
            <button type="button" className="link" onClick={() => setRejecting(null)}>Cancel</button>
          </form>
        </Card>)}
      {hist && <History api={api} path={`/payroll/runs/${hist.id}/history`} title={`Approval history – run ${hist.period_label} (#${hist.id})`} onClose={() => setHist(null)} />}
      {selected && <RunRecords api={api} run={selected} employees={emps.data} onClose={() => setSel(null)} />}
    </>
  )
}

function PaymentHistory({ api }) {
  const emps = useEmployees(api)
  const [emp, setEmp] = useState(null)
  const hist = useLoad(() => (emp ? api.get(`/employees/${emp}/payroll-records`) : Promise.resolve([])), [emp])
  return (
    <>
      <Runs api={api} onlyProcessed />
      <Card title="Payroll history of one employee">
        <EmployeePicker employees={emps.data} value={emp} onChange={setEmp} />
        <Notice error={hist.error} />
        {emp && <Table loading={hist.loading} rows={(hist.data || []).map((h) => ({ ...h, id: h.run_id }))} empty="No payroll records for this employee." columns={[
          { key: 'period_label', label: 'Period' }, { key: 'status', label: 'Run status' }, ...BREAKDOWN]} />}
      </Card>
    </>
  )
}

export const sections = (api) => ({
  ...(api.can('report:read') ? { Dashboard } : {}), Approvals, 'Payroll runs': Runs, 'Salary rates': Rates, 'Allowances, bonuses, overtime, deductions': PayItems,
  Employees, 'Payment history': PaymentHistory, ...(api.can('payment:read') ? { Payments } : {}), ...(api.can('budget:read') ? { Budgets } : {}), ...(api.can('report:read') ? { Reports } : {}),
})
