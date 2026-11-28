import { useState } from 'react'
import { Card, Field, Notice, Table, fmtMoney, useAction, useLoad } from './ui.jsx'

const money = (key, label) => ({ label, num: true, render: (r) => fmtMoney(r[key]) })

// Inbox of everything the signed-in user may decide now (never their own requests).
export default function Approvals({ api }) {
  const inbox = useLoad(() => api.get('/approvals/pending'))
  const [msg, act] = useAction()
  const [reject, setReject] = useState(null)
  const [err, setErr] = useState(null)
  const decide = async (path, body, text) => { if (await act(() => api.post(path, body), text)) { setReject(null); inbox.reload() } }
  const pct = (a, b) => (b ? `${((Number(a) - Number(b)) / Number(b) * 100).toFixed(1)}%` : 'first rate')
  const d = inbox.data
  return (
    <>
      <div className="grid">
        <div className="stat"><div className="label">Waiting for you</div><div className="value">{d ? d.count : '…'}</div><div className="hint">items you are allowed to decide</div></div>
      </div>
      <Notice error={err || msg.error || inbox.error} ok={!err && msg.ok} />
      {reject && (
        <Card title={`Reject: ${reject.label}`}>
          <form className="row wrap" onSubmit={(e) => { e.preventDefault(); if (reject.comment.trim().length < 3) return setErr('Give a reason (at least 3 characters).'); setErr(null); decide(reject.path, { comment: reject.comment.trim() }, 'Rejected') }}>
            <Field label="Reason *"><input value={reject.comment} maxLength={500} onChange={(e) => setReject({ ...reject, comment: e.target.value })} /></Field>
            <button className="danger" disabled={msg.busy}>Reject</button>
            <button type="button" className="link" onClick={() => setReject(null)}>Cancel</button>
          </form>
        </Card>)}
      {d?.leave_requests && (
        <Card title="Leave requests awaiting a decision">
          <Table loading={inbox.loading} rows={d.leave_requests} empty="Nothing to approve." columns={[
            { key: 'employee', label: 'Employee' }, { key: 'leave_type', label: 'Type' },
            { key: 'start_date', label: 'From' }, { key: 'end_date', label: 'To' }, { key: 'days', label: 'Days', num: true },
            { key: 'reason', label: 'Reason' },
            { label: '', render: (r) => (<>
              <button className="small" disabled={msg.busy} onClick={() => decide(`/leave/requests/${r.id}/approve`, {}, `Leave for ${r.employee} approved`)}>Approve</button>
              <button className="small ghost" onClick={() => setReject({ path: `/leave/requests/${r.id}/reject`, label: `leave of ${r.employee}`, comment: '' })}>Reject</button></>) }]} />
        </Card>)}
      {d && 'salary_rates' in d && !(d.salary_rates.length === 0 && !api.can('salary_rate:approve')) && <Card title="Salary changes awaiting approval">
        <p className="muted small">You never see your own requests here (separation of duties).</p>
        <Table loading={inbox.loading} rows={d.salary_rates} empty="Nothing to approve." columns={[
          { key: 'employee', label: 'Employee' }, money('current_amount', 'Current'), money('amount', 'Requested'),
          { label: 'Change', num: true, render: (r) => pct(r.amount, r.current_amount) },
          { key: 'effective_from', label: 'From' }, { key: 'reason', label: 'Reason' }, { key: 'requested_by', label: 'Requested by' },
          { label: '', render: (r) => (<>
            <button className="small" disabled={msg.busy} onClick={() => decide(`/salary-rates/${r.id}/approve`, {}, `Salary change for ${r.employee} approved`)}>Approve</button>
            <button className="small ghost" onClick={() => setReject({ path: `/salary-rates/${r.id}/reject`, label: `salary change for ${r.employee}`, comment: '' })}>Reject</button></>) }]} />
      </Card>}
      {api.can('payroll_run:approve') && <Card title="Payroll runs awaiting your approval">
        <Table loading={inbox.loading} rows={d?.payroll_runs} empty="Nothing to approve." columns={[
          { key: 'period_label', label: 'Period' }, money('total_net', 'Total net'),
          { label: 'Level', render: (r) => `${r.level} of ${r.of}` },
          { label: '', render: (r) => (<>
            <button className="small" disabled={msg.busy} onClick={() => decide(`/payroll/runs/${r.id}/approve`, {}, `Run ${r.period_label} approved at level ${r.level}`)}>Approve</button>
            <button className="small ghost" onClick={() => setReject({ path: `/payroll/runs/${r.id}/reject`, label: `run ${r.period_label}`, comment: '' })}>Reject</button></>) }]} />
      </Card>}
    </>
  )
}

