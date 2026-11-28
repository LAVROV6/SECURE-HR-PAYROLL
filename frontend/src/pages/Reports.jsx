import { useState } from 'react'
import { HBars, StackedBars } from '../components/Charts.jsx'
import { BudgetAlerts } from './Budgets.jsx'
import { Card, Field, Notice, PERIOD_RE, Table, fmtMoney, useAction, useLoad } from '../components/ui.jsx'

const thisYear = new Date().getFullYear()
const SERIES = [
  { key: 'basic', label: 'Basic salary', color: 'var(--c1)' },
  { key: 'extras', label: 'Allowances + bonuses', color: 'var(--c2)' },
  { key: 'overtime', label: 'Overtime', color: 'var(--c3)' },
]
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
const money = (key, label) => ({ label, num: true, render: (r) => fmtMoney(r[key]) })
const AMOUNTS = [money('basic', 'Basic'), money('allowances', 'Allowances'), money('bonuses', 'Bonuses'), money('overtime', 'Overtime'),
  money('gross', 'Gross'), money('deductions', 'Deductions'), money('net', 'Net')]

const withQuery = (base, fmt, q) => `${base}/${fmt}${q ? `?${q}` : ''}`

function ExportButtons({ api, base, q, name }) {
  const [msg, act] = useAction()
  return (
    <span>
      <button className="small secondary" disabled={msg.busy} onClick={() => act(() => api.download(withQuery(base, 'pdf', q), `${name}.pdf`), 'PDF downloaded')}>Export PDF</button>
      <button className="small secondary" disabled={msg.busy} onClick={() => act(() => api.download(withQuery(base, 'xlsx', q), `${name}.xlsx`), 'Excel downloaded')}>Export Excel</button>
      {msg.error && <span className="badge err" role="alert">{msg.error}</span>}
    </span>
  )
}

function YearPicker({ year, setYear }) {
  return <Field label="Year"><select value={year} onChange={(e) => setYear(Number(e.target.value))}>
    {[0, 1, 2, 3].map((d) => <option key={d}>{thisYear - d}</option>)}</select></Field>
}

export function Dashboard({ api }) {
  const [year, setYear] = useState(thisYear)
  const k = useLoad(() => api.get('/reports/dashboard'))
  const m = useLoad(() => api.get(`/reports/payroll/monthly?year=${year}`), [year])
  const d = useLoad(() => api.get(`/reports/payroll/departments?year=${year}`), [year])
  const rows = (m.data?.rows || []).map((r, i) => ({ ...r, label: MONTHS[i], extras: Number(r.allowances) + Number(r.bonuses) }))
  const x = k.data
  const tile = (label, value, hint) => <div className="stat"><div className="label">{label}</div><div className="value">{value ?? '…'}</div><div className="hint">{hint}</div></div>
  return (
    <>
      <Notice error={k.error || m.error || d.error} />
      {api.can('budget:read') && <BudgetAlerts api={api} />}
      <div className="grid">
        {tile('Active employees', x?.active_employees, 'status ACTIVE')}
        {tile(`Net paid ${x?.year ?? ''}`, x ? fmtMoney(x.ytd_net) : null, 'approved + processed runs, year to date')}
        {tile('Last final run', x?.last_run ? fmtMoney(x.last_run.total_net) : (x ? '–' : null), x?.last_run ? `${x.last_run.period} · ${x.last_run.status}` : 'none yet')}
        {tile('Runs awaiting approval', x?.runs_awaiting_approval, 'status CALCULATED')}
      </div>
      <div className="toolbar"><YearPicker year={year} setYear={setYear} /></div>
      <StackedBars title={`Gross payroll by month, ${year}`} rows={rows} series={SERIES}
        actions={<ExportButtons api={api} base="/reports/payroll/monthly" q={`year=${year}`} name={`payroll_monthly_${year}`} />} />
      <HBars title={`Gross expenditure by department, ${year}`} valueLabel="Gross"
        rows={(d.data?.rows || []).map((r) => ({ label: r.department, value: r.gross }))}
        actions={<ExportButtons api={api} base="/reports/payroll/departments" q={`year=${year}`} name={`payroll_departments_${year}`} />} />
    </>
  )
}

export default function Reports({ api }) {
  const [year, setYear] = useState(thisYear)
  const [period, setPeriod] = useState('')
  const pOk = !period || PERIOD_RE.test(period)
  const annual = useLoad(() => api.get(`/reports/payroll/annual?year=${year}`), [year])
  const dept = useLoad(() => (pOk ? api.get(`/reports/payroll/departments?year=${year}${period ? `&period=${period}` : ''}`) : Promise.resolve(null)), [year, period])
  const monthly = useLoad(() => api.get(`/reports/payroll/monthly?year=${year}`), [year])
  const tot = (d) => (d?.totals ? [{ ...d.totals, id: 'total' }] : [])
  return (
    <>
      <p className="muted">Reports include only APPROVED and PROCESSED payroll runs. Amounts are decrypted on the server for this report only; exports are audit-logged.</p>
      <div className="toolbar"><YearPicker year={year} setYear={setYear} /></div>
      <Card>
        <div className="card-head"><h3>Monthly payroll report {year}</h3><ExportButtons api={api} base="/reports/payroll/monthly" q={`year=${year}`} name={`payroll_monthly_${year}`} /></div>
        <Notice error={monthly.error} />
        <Table loading={monthly.loading} rows={[...(monthly.data?.rows || []).map((r) => ({ ...r, id: r.period })), ...tot(monthly.data)]} columns={[
          { key: 'period', label: 'Period' }, { key: 'employees', label: 'Employees', num: true }, ...AMOUNTS]} />
      </Card>
      <Card>
        <div className="card-head"><h3>Department expenditure</h3><ExportButtons api={api} base="/reports/payroll/departments" q={`year=${year}${period && pOk ? `&period=${period}` : ''}`} name="payroll_departments" /></div>
        <Field label="Single month (YYYY-MM, optional)"><input value={period} placeholder={`${year}-01`} onChange={(e) => setPeriod(e.target.value.trim())} /></Field>
        <Notice error={!pOk ? 'Month must look like 2026-11.' : dept.error} />
        <Table loading={dept.loading} rows={[...(dept.data?.rows || []).map((r) => ({ ...r, id: r.department })), ...tot(dept.data)]} empty="No approved payroll in this period." columns={[
          { key: 'department', label: 'Department' }, { key: 'employees', label: 'Employees', num: true }, ...AMOUNTS]} />
      </Card>
      <Card>
        <div className="card-head"><h3>Annual report by employee {year}</h3><ExportButtons api={api} base="/reports/payroll/annual" q={`year=${year}`} name={`payroll_annual_${year}`} /></div>
        <Notice error={annual.error} />
        <Table loading={annual.loading} rows={[...(annual.data?.rows || []).map((r) => ({ ...r, id: r.employee_id })), ...tot(annual.data)]} empty="No approved payroll this year." columns={[
          { key: 'employee', label: 'Employee' }, { key: 'months', label: 'Months', num: true }, ...AMOUNTS]} />
      </Card>
    </>
  )
}
