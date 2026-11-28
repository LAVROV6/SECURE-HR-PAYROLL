import { useState } from 'react'
import Payslip from '../components/Payslip.jsx'
import { Card, ConfirmButton, Notice, Pager, Table, fmtMoney, useAction, useLoad } from '../components/ui.jsx'
import { BalanceTable, LeaveBadge, LeaveRequestForm } from './Leave.jsx'

const ST = { PRESENT: 'ok', LATE: 'warn', ABSENT: 'err', ON_LEAVE: 'info' }

function Overview({ api, go }) {
  const p = useLoad(() => api.get('/self/profile'))
  const s = useLoad(() => api.get('/self/salary'))
  const b = useLoad(() => api.get('/self/leave/balances'))
  const slips = useLoad(() => api.get('/self/payslips'))
  const d = p.data
  const annual = (b.data || []).find((x) => x.code === 'ANNUAL')
  return (
    <>
      <Notice error={p.error || s.error || b.error} />
      <div className="grid">
        <div className="stat"><div className="label">Current monthly salary</div><div className="value">{s.data ? (s.data.current ? fmtMoney(s.data.current.amount) : '–') : '…'}</div><div className="hint">{s.data?.current ? `since ${s.data.current.effective_from}` : 'no active rate'}</div></div>
        <div className="stat"><div className="label">Annual leave available</div><div className="value">{annual ? annual.available : '…'}</div><div className="hint">{annual ? `of ${annual.entitlement} days · ${annual.pending} pending` : ''}</div></div>
        <div className="stat"><div className="label">Last payslip</div><div className="value">{slips.data ? (slips.data[0] ? fmtMoney(slips.data[0].net) : '–') : '…'}</div><div className="hint">{slips.data?.[0] ? `net, ${slips.data[0].period_label}` : 'none yet'}</div></div>
      </div>
      <Card title="My personal information">
        <p className="muted small">Stored encrypted. To correct anything, contact HR.</p>
        {d && <dl className="kv">
          <dt>Employee no.</dt><dd>{d.employee_number}</dd><dt>Name</dt><dd>{d.first_name} {d.last_name}</dd>
          <dt>Department</dt><dd>{d.department}</dd><dt>Category</dt><dd>{d.category}</dd><dt>Status</dt><dd>{d.status}</dd>
          <dt>Hire date</dt><dd>{d.hire_date || '–'}</dd><dt>E-mail</dt><dd>{d.email || '–'}</dd><dt>Phone</dt><dd>{d.phone || '–'}</dd>
          <dt>Address</dt><dd>{d.address || '–'}</dd><dt>National ID</dt><dd>{d.national_id || '–'}</dd>
          <dt>Date of birth</dt><dd>{d.date_of_birth || '–'}</dd><dt>Bank account</dt><dd>{d.bank_account_masked || '–'}</dd>
        </dl>}
      </Card>
      <Card title="Salary history"><Table loading={s.loading} rows={(s.data?.history || []).map((h, i) => ({ ...h, id: i }))} empty="No salary recorded." columns={[
        { label: 'Monthly amount', num: true, render: (h) => fmtMoney(h.amount) }, { key: 'effective_from', label: 'From' }, { key: 'effective_to', label: 'To' }]} />
        <button className="small secondary" onClick={() => go('My leave')}>Request leave</button>
      </Card>
    </>
  )
}

function Payslips({ api }) {
  const l = useLoad(() => api.get('/self/payslips'))
  const [sel, setSel] = useState(null)
  return (
    <>
      <Card title="My payslips">
        <Notice error={l.error} />
        <Table loading={l.loading} rows={(l.data || []).map((x) => ({ ...x, id: x.run_id }))} empty="No payslips yet (they appear once payroll is processed)." columns={[
          { key: 'period_label', label: 'Period' }, { label: 'Gross', num: true, render: (x) => fmtMoney(x.gross) },
          { label: 'Deductions', num: true, render: (x) => fmtMoney(x.deductions) }, { label: 'Net', num: true, render: (x) => <b>{fmtMoney(x.net)}</b> },
          { label: '', render: (x) => <button className="small" onClick={() => setSel(x.run_id)}>Open</button> }]} />
      </Card>
      {sel && <Payslip api={api} path={`/self/payslips/${sel}`} onClose={() => setSel(null)} />}
    </>
  )
}

function MyAttendance({ api }) {
  const [offset, setOffset] = useState(0)
  const a = useLoad(() => api.get(`/self/attendance?limit=31&offset=${offset}`), [offset])
  const [msg, act] = useAction()
  const t = a.data?.today
  const clock = async (what) => { if (await act(() => api.post(`/self/attendance/clock-${what}`), what === 'in' ? 'Clocked in' : 'Clocked out')) a.reload() }
  return (
    <>
      {a.data?.self_clock_enabled && (
        <Card title="Today">
          <p>{t ? `In ${t.clock_in || '–'} · Out ${t.clock_out || '–'} · ${t.status}${t.minutes_late ? ` (${t.minutes_late} min late)` : ''}` : 'Not clocked in yet.'}</p>
          <button disabled={msg.busy || !!t?.clock_in} onClick={() => clock('in')}>Clock in</button>{' '}
          <button className="secondary" disabled={msg.busy || !t?.clock_in || !!t?.clock_out} onClick={() => clock('out')}>Clock out</button>
          <Notice {...msg} />
        </Card>)}
      <Card title="My attendance history">
        <Notice error={a.error} />
        <Table loading={a.loading} rows={a.data?.items} empty="No attendance recorded." columns={[
          { key: 'work_date', label: 'Date' }, { label: 'Status', render: (r) => <span className={`badge ${ST[r.status]}`}>{r.status}</span> },
          { key: 'clock_in', label: 'In' }, { key: 'clock_out', label: 'Out' }, { key: 'minutes_late', label: 'Late min', num: true },
          { key: 'worked_hours', label: 'Worked h', num: true }, { key: 'overtime_hours', label: 'Overtime h', num: true }]} />
        <Pager total={a.data?.total} limit={31} offset={offset} onChange={setOffset} />
      </Card>
    </>
  )
}

function MyLeave({ api }) {
  const types = useLoad(() => api.get('/self/leave/types'))
  const bal = useLoad(() => api.get('/self/leave/balances'))
  const reqs = useLoad(() => api.get('/self/leave/requests'))
  const [msg, act] = useAction()
  const reload = () => { bal.reload(); reqs.reload() }
  return (
    <>
      <Card title="My leave balances"><BalanceTable rows={bal.data} loading={bal.loading} /></Card>
      <Card title="Request leave">
        <LeaveRequestForm api={api} types={types.data} balances={bal.data} path="/self/leave/requests" onDone={reload} />
      </Card>
      <Card title="My requests">
        <Notice {...msg} error={msg.error || reqs.error} />
        <Table loading={reqs.loading} rows={reqs.data} empty="No leave requests yet." columns={[
          { key: 'leave_type', label: 'Type' }, { key: 'start_date', label: 'From' }, { key: 'end_date', label: 'To' },
          { key: 'days', label: 'Days', num: true }, { label: 'Status', render: (r) => <LeaveBadge s={r.status} /> },
          { key: 'reason', label: 'Reason' }, { key: 'decision_comment', label: 'HR note' },
          { label: '', render: (r) => (['PENDING', 'APPROVED'].includes(r.status)
            ? <ConfirmButton onConfirm={async () => { if (await act(() => api.post(`/self/leave/requests/${r.id}/cancel`), 'Request cancelled')) reload() }}>Cancel</ConfirmButton> : null) }]} />
      </Card>
    </>
  )
}

function Contracts({ api }) {
  const c = useLoad(() => api.get('/self/contracts'))
  return (
    <Card title="My employment contracts">
      <Notice error={c.error} />
      <Table loading={c.loading} rows={c.data} empty="No contracts recorded." columns={[
        { key: 'contract_type', label: 'Type' }, { key: 'position_title', label: 'Position' },
        { key: 'start_date', label: 'Start' }, { key: 'end_date', label: 'End' }, { key: 'status', label: 'Status' }]} />
    </Card>
  )
}

export const sections = () => ({ Overview, 'My payslips': Payslips, 'My attendance': MyAttendance, 'My leave': MyLeave, 'My contracts': Contracts })
