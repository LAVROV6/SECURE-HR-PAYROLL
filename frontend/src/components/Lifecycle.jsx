import { useState } from 'react'
import { Card, Field, Notice, Table, today, useAction, useLoad } from './ui.jsx'

const EVENT = {
  HIRED: 'Hired', DEPARTMENT_CHANGE: 'Department changed', STATUS_CHANGE: 'Status changed', CATEGORY_CHANGE: 'Category changed',
  CONTRACT_START: 'Contract started', CONTRACT_END: 'Contract ended', ONBOARDING_STARTED: 'Onboarding started',
  ONBOARDING_COMPLETED: 'Onboarding completed', OFFBOARDING_COMPLETED: 'Offboarding completed', OFFBOARDED: 'Offboarded (terminated)',
}
const detail = (d) => (!d ? '' : d.from !== undefined ? `${d.from} → ${d.to}` : Object.entries(d).map(([k, v]) => `${k.replaceAll('_', ' ')}: ${v}`).join(' · '))

// Employment history + onboarding / offboarding for one employee.
export default function Lifecycle({ api, employee, onChanged }) {
  const hist = useLoad(() => api.get(`/employees/${employee.id}/history`), [employee.id])
  const lc = useLoad(() => api.get(`/employees/${employee.id}/lifecycle`), [employee.id])
  const [msg, act] = useAction()
  const [task, setTask] = useState({ process: 'ONBOARDING', title: '' })
  const [off, setOff] = useState({ last_working_day: today(), reason: '' })
  const [err, setErr] = useState(null)
  const manage = api.can('employee:update')
  const reload = () => { hist.reload(); lc.reload(); onChanged?.() }
  const run = async (fn, text) => { if (await act(fn, text)) reload() }
  const terminated = employee.status === 'TERMINATED'
  return (
    <>
      <Card title={`Employment history · ${employee.employee_number} ${employee.first_name} ${employee.last_name}`}>
        <Notice error={hist.error} />
        <Table loading={hist.loading} rows={hist.data} empty="No history yet." columns={[
          { key: 'effective_date', label: 'Effective' }, { label: 'Event', render: (e) => EVENT[e.event_type] || e.event_type },
          { label: 'Details', render: (e) => detail(e.details) }, { key: 'by', label: 'By' }]} />
      </Card>
      <Card title="Onboarding and offboarding">
        <Notice error={err || msg.error || lc.error} ok={!err && msg.ok} />
        {['ONBOARDING', 'OFFBOARDING'].map((p) => {
          const g = lc.data?.[p]
          return (
            <div key={p} style={{ marginBottom: '1rem' }}>
              <h3>{p === 'ONBOARDING' ? 'Onboarding' : 'Offboarding'} {g && g.total > 0 && <span className={`badge ${g.done === g.total ? 'ok' : 'warn'}`}>{g.done}/{g.total} done</span>}</h3>
              {g && g.total > 0 ? (
                <Table rows={g.tasks} columns={[
                  { label: 'Done', render: (t) => <input type="checkbox" aria-label={`Done: ${t.title}`} disabled={!manage || msg.busy} checked={t.done} onChange={(e) => run(() => api.post(`/lifecycle-tasks/${t.id}`, { done: e.target.checked }), e.target.checked ? `“${t.title}” done` : `“${t.title}” reopened`)} /> },
                  { key: 'title', label: 'Task' }, { key: 'done_by', label: 'By' },
                  { label: 'When', render: (t) => (t.done_at || '').replace('T', ' ').slice(0, 16) }]} />
              ) : <p className="muted small">Not started.</p>}
              {p === 'ONBOARDING' && manage && g && g.total === 0 && !terminated &&
                <button className="small" onClick={() => run(() => api.post(`/employees/${employee.id}/onboarding`), 'Onboarding checklist created')}>Start onboarding</button>}
            </div>
          )
        })}
        {manage && (
          <form className="row wrap" onSubmit={(e) => { e.preventDefault(); if (task.title.trim().length < 3) return setErr('Task title needs at least 3 characters.'); setErr(null); run(() => api.post(`/employees/${employee.id}/lifecycle-tasks`, { process: task.process, title: task.title.trim() }), 'Task added').then(() => setTask({ ...task, title: '' })) }}>
            <Field label="Add task to"><select value={task.process} onChange={(e) => setTask({ ...task, process: e.target.value })}><option>ONBOARDING</option><option>OFFBOARDING</option></select></Field>
            <Field label="Task"><input value={task.title} maxLength={150} onChange={(e) => setTask({ ...task, title: e.target.value })} /></Field>
            <button className="secondary" disabled={msg.busy}>Add task</button>
          </form>)}
        {manage && !terminated && (
          <fieldset><legend>Offboard (terminate employment)</legend>
            <p className="muted small">Sets the status to TERMINATED, ends active contracts on the last day, cancels leave after it, deactivates the employee's portal account and creates the offboarding checklist, all in one step.</p>
            <form className="row wrap" onSubmit={(e) => { e.preventDefault(); if (off.reason.trim().length < 3) return setErr('A reason is required.'); setErr(null); run(() => api.post(`/employees/${employee.id}/offboard`, { last_working_day: off.last_working_day, reason: off.reason.trim() }), 'Employee offboarded') }}>
              <Field label="Last working day"><input type="date" value={off.last_working_day} onChange={(e) => setOff({ ...off, last_working_day: e.target.value })} /></Field>
              <Field label="Reason *"><input value={off.reason} maxLength={200} onChange={(e) => setOff({ ...off, reason: e.target.value })} /></Field>
              <button className="danger" disabled={msg.busy}>Offboard</button>
            </form>
          </fieldset>)}
      </Card>
    </>
  )
}
