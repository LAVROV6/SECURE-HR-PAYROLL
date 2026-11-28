import { useState } from 'react'
import Attendance from './Attendance.jsx'
import Leave from './Leave.jsx'
import Approvals from '../components/Approvals.jsx'
import Lifecycle from '../components/Lifecycle.jsx'
import EmployeePicker, { useEmployees } from '../components/EmployeePicker.jsx'
import { Card, ConfirmButton, Field, Notice, Table, fmtMoney, useAction, useLoad } from '../components/ui.jsx'

const CATEGORIES = ['ACADEMIC', 'ADMINISTRATIVE', 'TECHNICAL']
const STATUSES = ['ACTIVE', 'ON_LEAVE', 'SUSPENDED', 'TERMINATED']
const CONTRACT_TYPES = ['PERMANENT', 'FIXED_TERM', 'PART_TIME', 'VISITING']
const empty = { employee_number: '', first_name: '', last_name: '', email: '', category: 'ACADEMIC', department_id: '',
  hire_date: '', national_id: '', date_of_birth: '', phone: '', address: '', bank_account: '' }
const clean = (o) => Object.fromEntries(Object.entries(o).filter(([, v]) => v !== '' && v !== undefined))
const today = () => new Date().toISOString().slice(0, 10)

function validateEmployee(f, isNew) {
  if (isNew && !/^[A-Za-z0-9_-]{1,30}$/.test(f.employee_number)) return 'Employee no.: letters, digits, dash or underscore (max 30).'
  if (!f.first_name.trim() || !f.last_name.trim()) return 'First and last name are required.'
  if (!f.department_id) return 'Choose a department.'
  if (f.email && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(f.email)) return 'Email address is not valid.'
  if (isNew && f.national_id && f.national_id.trim().length < 4) return 'National ID looks too short.'
  if (f.date_of_birth && f.date_of_birth > today()) return 'Date of birth cannot be in the future.'
  return null
}

function EmployeeForm({ value, onChange, depts, isNew, onSubmit, busy, submitText, onCancel }) {
  const set = (k) => (e) => onChange({ ...value, [k]: e.target.value })
  return (
    <form onSubmit={onSubmit} noValidate>
      <fieldset><legend>Employment</legend><div className="row wrap">
        {isNew && <Field label="Employee no. *"><input value={value.employee_number} onChange={set('employee_number')} /></Field>}
        <Field label="First name *"><input value={value.first_name} onChange={set('first_name')} /></Field>
        <Field label="Last name *"><input value={value.last_name} onChange={set('last_name')} /></Field>
        <Field label="Category"><select value={value.category} onChange={set('category')}>{CATEGORIES.map((c) => <option key={c}>{c}</option>)}</select></Field>
        <Field label="Department *"><select value={value.department_id} onChange={set('department_id')}>
          <option value="">Select…</option>
          {(depts || []).filter((d) => d.is_active || String(d.id) === String(value.department_id))
            .map((d) => <option key={d.id} value={d.id}>{d.code} – {d.name}</option>)}</select></Field>
        {isNew ? <Field label="Hire date"><input type="date" value={value.hire_date} onChange={set('hire_date')} /></Field>
          : <Field label="Status"><select value={value.status} onChange={set('status')} disabled={value.status === 'TERMINATED'}>{(value.status === 'TERMINATED' ? STATUSES : STATUSES.filter((s) => s !== 'TERMINATED')).map((s) => <option key={s}>{s}</option>)}</select></Field>}
        <Field label="Email"><input type="email" value={value.email || ''} onChange={set('email')} /></Field>
      </div></fieldset>
      <fieldset><legend>Personal data (stored encrypted with AES-256-GCM)</legend><div className="row wrap">
        {isNew && <Field label="National ID"><input value={value.national_id} onChange={set('national_id')} /></Field>}
        {isNew && <Field label="Date of birth"><input type="date" max={today()} value={value.date_of_birth} onChange={set('date_of_birth')} /></Field>}
        <Field label="Phone"><input value={value.phone || ''} onChange={set('phone')} /></Field>
        <Field label="Address"><input value={value.address || ''} onChange={set('address')} /></Field>
        <Field label={isNew ? 'Bank account (HR can write, not read)' : 'New bank account (leave blank to keep)'}>
          <input value={value.bank_account || ''} onChange={set('bank_account')} /></Field>
      </div></fieldset>
      <button disabled={busy}>{submitText}</button>
      {onCancel && <button type="button" className="link" onClick={onCancel}>Cancel</button>}
    </form>
  )
}

function Employees({ api }) {
  const emps = useEmployees(api)
  const depts = useLoad(() => api.get('/departments'))
  const [form, setForm] = useState(empty)
  const [edit, setEdit] = useState(null)
  const [view, setView] = useState(null)
  const [q, setQ] = useState('')
  const [status, setStatus] = useState('')
  const [msg, act] = useAction()
  const [err, setErr] = useState(null)
  const deptName = (id) => (depts.data || []).find((d) => d.id === id)?.code ?? id
  const rows = (emps.data || []).filter((e) => (!status || e.status === status) &&
    `${e.employee_number} ${e.first_name} ${e.last_name} ${e.email || ''}`.toLowerCase().includes(q.toLowerCase()))
  const pii = api.can('employee:read_pii')

  const create = async (e) => {
    e.preventDefault()
    const v = validateEmployee(form, true)
    setErr(v)
    if (v) return
    const body = clean({ ...form, department_id: Number(form.department_id) })
    if (await act(() => api.post('/employees', body), `Employee ${form.employee_number} registered`)) { setForm(empty); emps.reload() }
  }
  const startEdit = (e) => {
    setView(null); setErr(null)
    setEdit({ id: e.id, first_name: e.first_name, last_name: e.last_name, email: e.email || '', category: e.category,
      department_id: String(e.department_id), status: e.status, phone: e.phone || '', address: e.address || '', bank_account: '' })
  }
  const saveEdit = async (ev) => {
    ev.preventDefault()
    const v = validateEmployee(edit, false)
    setErr(v)
    if (v) return
    const { id, ...rest } = edit
    const body = { ...clean({ ...rest, department_id: Number(rest.department_id) }),
      email: rest.email || null, phone: rest.phone || null, address: rest.address || null }
    if (await act(() => api.patch(`/employees/${id}`, body), 'Employee updated')) { setEdit(null); emps.reload() }
  }
  const openView = async (e) => {
    setEdit(null)
    const d = await act(() => api.get(`/employees/${e.id}`), 'Record opened (this access is audit-logged)')
    if (d) setView(d)
  }

  return (
    <>
      {api.can('employee:create') && !edit && (
        <Card title="Register employee">
          <EmployeeForm value={form} onChange={setForm} depts={depts.data} isNew onSubmit={create} busy={msg.busy} submitText="Register" />
        </Card>
      )}
      {edit && (
        <Card title={`Edit employee #${edit.id}`}>
          <EmployeeForm value={edit} onChange={setEdit} depts={depts.data} onSubmit={saveEdit} busy={msg.busy} submitText="Save changes" onCancel={() => setEdit(null)} />
        </Card>
      )}
      <Notice error={err || msg.error} ok={!err && msg.ok} />
      {view && (
        <Card title={`Employee record ${view.employee_number}`}>
          <Table rows={Object.entries(view).map(([k, v]) => ({ id: k, k, v }))} columns={[
            { label: 'Field', render: (r) => r.k.replaceAll('_', ' ') }, { label: 'Value', render: (r) => (r.k === 'department_id' ? deptName(r.v) : String(r.v ?? '')) }]} />
          <button className="small" onClick={() => setView(null)}>Close</button>
        </Card>
      )}
      {view && <Lifecycle api={api} employee={view} onChanged={async () => { emps.reload(); const d = await api.get(`/employees/${view.id}`).catch(() => null); if (d) setView(d) }} />}
      <Card title={`Employees${emps.data ? ` (${rows.length})` : ''}`}>
        <div className="row wrap">
          <Field label="Search (number, name, email)"><input value={q} onChange={(e) => setQ(e.target.value)} /></Field>
          <Field label="Status"><select value={status} onChange={(e) => setStatus(e.target.value)}><option value="">any</option>{STATUSES.map((s) => <option key={s}>{s}</option>)}</select></Field>
        </div>
        <Notice error={emps.error} />
        <Table loading={emps.loading} rows={rows} empty={emps.data?.length ? 'No employee matches the filter.' : 'No employees yet.'} columns={[
          { key: 'employee_number', label: 'No.' },
          { label: 'Name', render: (e) => `${e.first_name} ${e.last_name}` },
          { key: 'category', label: 'Category' }, { label: 'Dept', render: (e) => deptName(e.department_id) },
          { key: 'status', label: 'Status' }, { key: 'email', label: 'Email' },
          ...(pii ? [{ key: 'national_id', label: 'National ID' }, { key: 'phone', label: 'Phone' }] : []),
          { label: '', render: (e) => (
            <>
              <button className="small" onClick={() => openView(e)}>View</button>
              {api.can('employee:update') && <button className="small" onClick={() => startEdit(e)}>Edit</button>}
            </>) },
        ]} />
      </Card>
    </>
  )
}

function Contracts({ api }) {
  const emps = useEmployees(api)
  const [emp, setEmp] = useState(null)
  const list = useLoad(() => (emp ? api.get(`/employees/${emp}/contracts`) : Promise.resolve([])), [emp])
  const blank = { contract_type: 'PERMANENT', position_title: '', start_date: '', end_date: '' }
  const [form, setForm] = useState(blank)
  const [endFor, setEndFor] = useState(null)
  const [msg, act] = useAction()
  const [err, setErr] = useState(null)
  const create = async (e) => {
    e.preventDefault()
    setErr(null)
    if (!form.start_date) return setErr('Start date is required.')
    if (form.end_date && form.end_date < form.start_date) return setErr('End date must be after the start date.')
    if (await act(() => api.post(`/employees/${emp}/contracts`, clean(form)), 'Contract created')) { setForm(blank); list.reload() }
  }
  const patch = async (c, body, text) => {
    if (await act(() => api.patch(`/contracts/${c.id}`, body), text)) { setEndFor(null); list.reload() }
  }
  return (
    <Card title="Employment contracts">
      <EmployeePicker employees={emps.data} value={emp} onChange={(v) => { setEmp(v); setErr(null) }} />
      {emp && api.can('contract:create') && (
        <form className="row wrap" onSubmit={create} noValidate>
          <Field label="Type"><select value={form.contract_type} onChange={(e) => setForm({ ...form, contract_type: e.target.value })}>
            {CONTRACT_TYPES.map((t) => <option key={t}>{t}</option>)}</select></Field>
          <Field label="Position"><input value={form.position_title} maxLength={100} onChange={(e) => setForm({ ...form, position_title: e.target.value })} /></Field>
          <Field label="Start *"><input type="date" value={form.start_date} onChange={(e) => setForm({ ...form, start_date: e.target.value })} /></Field>
          <Field label="End (optional)"><input type="date" min={form.start_date} value={form.end_date} onChange={(e) => setForm({ ...form, end_date: e.target.value })} /></Field>
          <button disabled={msg.busy}>Add contract</button>
        </form>
      )}
      <Notice error={err || msg.error || list.error} ok={!err && msg.ok} />
      {endFor && (
        <form className="row wrap" onSubmit={(e) => { e.preventDefault(); patch(endFor, { end_date: endFor.end_date, status: 'ENDED' }, 'Contract ended') }}>
          <Field label={`End date for contract #${endFor.id}`}><input type="date" required min={endFor.start_date} value={endFor.end_date} onChange={(e) => setEndFor({ ...endFor, end_date: e.target.value })} /></Field>
          <button disabled={msg.busy}>End contract</button>
          <button type="button" className="link" onClick={() => setEndFor(null)}>Cancel</button>
        </form>
      )}
      {emp && <Table loading={list.loading} rows={list.data} empty="No contracts for this employee." columns={[
        { key: 'contract_type', label: 'Type' }, { key: 'position_title', label: 'Position' },
        { key: 'start_date', label: 'Start' }, { key: 'end_date', label: 'End' }, { key: 'status', label: 'Status' },
        ...(api.can('contract:update') ? [{ label: '', render: (c) => (c.status === 'ACTIVE' ? (
          <>
            <button className="small" onClick={() => setEndFor({ ...c, end_date: c.end_date || today() })}>End</button>
            <ConfirmButton onConfirm={() => patch(c, { status: 'TERMINATED', end_date: c.end_date && c.end_date < today() ? c.end_date : today() }, 'Contract terminated')}>Terminate</ConfirmButton>
          </>) : null) }] : []),
      ]} />}
    </Card>
  )
}

function Salary({ api }) {
  const emps = useEmployees(api)
  const [emp, setEmp] = useState(null)
  const rates = useLoad(() => (emp ? api.get(`/employees/${emp}/salary-rates`) : Promise.resolve([])), [emp])
  return (
    <Card title="Salary information (read-only)">
      <p className="muted">HR can view authorized salary rates but cannot change them; changes are made by Finance.</p>
      <EmployeePicker employees={emps.data} value={emp} onChange={setEmp} />
      <Notice error={rates.error} />
      {emp && <Table loading={rates.loading} rows={rates.data} empty="No salary rate recorded yet." columns={[
        { label: 'Monthly rate', num: true, render: (r) => fmtMoney(r.amount) }, { key: 'effective_from', label: 'From' },
        { key: 'effective_to', label: 'To' }, { key: 'reason', label: 'Reason' }]} />}
    </Card>
  )
}

export const sections = (api) => ({ ...(api.can('approval:read') ? { Approvals } : {}), Employees, Contracts, ...(api.can('attendance:read') ? { Attendance } : {}), ...(api.can('leave:read') ? { Leave } : {}), ...(api.can('salary_rate:read') ? { 'Salary (read-only)': Salary } : {}) })
