import { useState } from 'react'
import EmployeePicker, { useEmployees } from '../components/EmployeePicker.jsx'
import History from '../components/History.jsx'
import { Card, Field, Notice, Pager, PERIOD_RE, Table, currentPeriod, today, useAction, useLoad } from '../components/ui.jsx'

const STATUS = ['PRESENT', 'LATE', 'ABSENT', 'ON_LEAVE']
const LIMIT = 25

export function AttendanceSummary({ api, refresh = 0 }) {
  const [period, setPeriod] = useState(currentPeriod())
  const valid = PERIOD_RE.test(period)
  const s = useLoad(() => (valid ? api.get(`/attendance/summary?period=${period}`) : Promise.resolve([])), [period, refresh])
  return (
    <Card title="Monthly attendance summary">
      <div className="row"><Field label="Period (YYYY-MM)"><input value={period} onChange={(e) => setPeriod(e.target.value.trim())} /></Field></div>
      <Notice error={!valid ? 'Period must look like 2026-11.' : s.error} />
      <Table loading={s.loading} rows={(s.data || []).map((r) => ({ ...r, id: r.employee_id }))} empty="No attendance recorded in this period." columns={[
        { key: 'employee', label: 'Employee' }, { key: 'present_days', label: 'Present', num: true },
        { key: 'late_days', label: 'Late', num: true }, { key: 'late_minutes', label: 'Late min', num: true },
        { key: 'absent_days', label: 'Absent', num: true }, { key: 'leave_days', label: 'Leave', num: true },
        { key: 'worked_hours', label: 'Worked h', num: true }, { key: 'overtime_hours', label: 'Overtime h', num: true }]} />
    </Card>
  )
}

export default function Attendance({ api }) {
  const emps = useEmployees(api)
  const manage = api.can('attendance:manage')
  const [desk, setDesk] = useState(null)
  const [filters, setFilters] = useState({ employee_id: '', date_from: '', date_to: '', status: '' })
  const [offset, setOffset] = useState(0)
  const qs = new URLSearchParams({ limit: LIMIT, offset, ...Object.fromEntries(Object.entries(filters).filter(([, v]) => v)) })
  const list = useLoad(() => api.get(`/attendance?${qs}`), [qs.toString()])
  const blank = { employee_id: null, work_date: today(), status: 'PRESENT', clock_in: '09:00', clock_out: '17:00', note: '' }
  const [form, setForm] = useState(blank)
  const [absDate, setAbsDate] = useState(today())
  const [hist, setHist] = useState(null)
  const [marked, setMarked] = useState(null)
  const [msg, act] = useAction()
  const [err, setErr] = useState(null)
  const setF = (k, v) => { setFilters({ ...filters, [k]: v }); setOffset(0) }
  const [tick, setTick] = useState(0)
  const done = (r) => { if (r) { list.reload(); setTick((t) => t + 1) } }

  const save = async (e) => {
    e.preventDefault()
    setErr(null)
    if (!form.employee_id) return setErr('Choose an employee.')
    if (form.note.trim().length < 3) return setErr('A reason (note) of at least 3 characters is required for manual entries.')
    if (form.status === 'PRESENT' && form.clock_out && form.clock_out <= form.clock_in) return setErr('Clock-out must be after clock-in.')
    const body = { employee_id: form.employee_id, work_date: form.work_date, status: form.status, note: form.note.trim(),
      ...(form.status === 'PRESENT' ? { clock_in: form.clock_in, ...(form.clock_out ? { clock_out: form.clock_out } : {}) } : {}) }
    done(await act(() => api.put('/attendance', body), 'Attendance saved (change recorded in its history)'))
  }
  return (
    <>
      {manage && (
        <div className="grid2">
          <Card title="Clock-in desk">
            <p className="muted small">Records the current time (server clock, configured time zone).</p>
            <EmployeePicker employees={(emps.data || []).filter((x) => x.status === 'ACTIVE')} value={desk} onChange={setDesk} />
            <button disabled={!desk || msg.busy} onClick={async () => done(await act(() => api.post('/attendance/clock-in', { employee_id: desk }), 'Clocked in'))}>Clock in</button>{' '}
            <button className="secondary" disabled={!desk || msg.busy} onClick={async () => done(await act(() => api.post('/attendance/clock-out', { employee_id: desk }), 'Clocked out'))}>Clock out</button>
            <hr style={{ border: 0, borderTop: '1px solid var(--line)', margin: '1rem 0' }} />
            <form className="row wrap" onSubmit={async (e) => { e.preventDefault(); setMarked(null); const r = await act(() => api.post('/attendance/mark-absences', { work_date: absDate }), `Absences marked for ${absDate}`); if (r) { setErr(null); list.reload(); setMarked(r); setTick((t) => t + 1) } }}>
              <Field label="Mark absences for"><input type="date" max={today()} value={absDate} onChange={(e) => setAbsDate(e.target.value)} /></Field>
              <button className="secondary" disabled={msg.busy}>Mark absences</button>
            </form>
            {marked && <div className="notice ok">{marked.absent} marked absent, {marked.on_leave} on approved leave.</div>}
          </Card>
          <Card title="Manual entry / correction">
            <form onSubmit={save} noValidate>
              <EmployeePicker employees={emps.data} value={form.employee_id} onChange={(v) => setForm({ ...form, employee_id: v })} />
              <div className="row wrap">
                <Field label="Date"><input type="date" max={today()} value={form.work_date} onChange={(e) => setForm({ ...form, work_date: e.target.value })} /></Field>
                <Field label="Status"><select value={form.status} onChange={(e) => setForm({ ...form, status: e.target.value })}>
                  {['PRESENT', 'ABSENT', 'ON_LEAVE'].map((s) => <option key={s}>{s}</option>)}</select></Field>
                {form.status === 'PRESENT' && <>
                  <Field label="In"><input type="time" value={form.clock_in} onChange={(e) => setForm({ ...form, clock_in: e.target.value })} /></Field>
                  <Field label="Out"><input type="time" value={form.clock_out} onChange={(e) => setForm({ ...form, clock_out: e.target.value })} /></Field></>}
              </div>
              <Field label="Reason *"><input value={form.note} maxLength={200} onChange={(e) => setForm({ ...form, note: e.target.value })} /></Field>
              <button disabled={msg.busy}>Save entry</button>
            </form>
          </Card>
        </div>
      )}
      <Notice error={err || msg.error} ok={!err && msg.ok} />
      <Card title="Attendance history">
        <div className="toolbar">
          <EmployeePicker employees={emps.data} value={filters.employee_id || null} onChange={(v) => setF('employee_id', v || '')} />
          <Field label="From"><input type="date" value={filters.date_from} onChange={(e) => setF('date_from', e.target.value)} /></Field>
          <Field label="To"><input type="date" value={filters.date_to} onChange={(e) => setF('date_to', e.target.value)} /></Field>
          <Field label="Status"><select value={filters.status} onChange={(e) => setF('status', e.target.value)}><option value="">any</option>{STATUS.map((s) => <option key={s}>{s}</option>)}</select></Field>
        </div>
        <Notice error={list.error} />
        <Table loading={list.loading} rows={list.data?.items} empty="No attendance records match." columns={[
          { key: 'work_date', label: 'Date' }, { key: 'employee', label: 'Employee' },
          { label: 'Status', render: (r) => <span className={`badge ${{ PRESENT: 'ok', LATE: 'warn', ABSENT: 'err', ON_LEAVE: 'info' }[r.status]}`}>{r.status}</span> },
          { key: 'clock_in', label: 'In' }, { key: 'clock_out', label: 'Out' },
          { key: 'minutes_late', label: 'Late min', num: true }, { key: 'worked_hours', label: 'Worked h', num: true },
          { key: 'overtime_hours', label: 'Overtime h', num: true }, { key: 'source', label: 'Source' }, { key: 'note', label: 'Note' },
          { label: '', render: (r) => <button className="small ghost" onClick={() => setHist(r)}>History</button> }]} />
        <Pager total={list.data?.total} limit={LIMIT} offset={offset} onChange={setOffset} />
      </Card>
      {hist && <History api={api} path={`/attendance/${hist.id}/history`} title={`Changes to ${hist.work_date} · ${hist.employee}`} onClose={() => setHist(null)} />}
      <AttendanceSummary api={api} refresh={tick} />
    </>
  )
}
