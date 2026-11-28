import { Card, Notice, Table, fmtMoney, useAction, useLoad } from './ui.jsx'

// Shows one payslip (JSON from `path`) and downloads the PDF from `${path}/pdf`.
export default function Payslip({ api, path, onClose }) {
  const p = useLoad(() => api.get(path), [path])
  const [msg, act] = useAction()
  const d = p.data
  const lines = d ? [
    { id: 'b', name: 'Basic salary', kind: 'BASIC', detail: '', amount: d.basic },
    ...d.items.map((i, n) => ({ id: n, ...i, detail: i.kind === 'OVERTIME' ? `${i.hours} h × ${fmtMoney(i.hourly_rate)}` : '' })),
  ] : []
  return (
    <Card>
      <div className="card-head">
        <h3>Payslip {d ? `${d.period_label} · ${d.employee.employee_number} ${d.employee.first_name} ${d.employee.last_name}` : ''}</h3>
        <div>
          <button className="small" disabled={!d || msg.busy} onClick={() => act(() => api.download(`${path}/pdf`, 'payslip.pdf'), 'PDF downloaded')}>Download PDF</button>
          {onClose && <button className="small ghost" onClick={onClose}>Close</button>}
        </div>
      </div>
      <Notice error={p.error || msg.error} ok={msg.ok} />
      {p.loading && !d && <p className="muted loading">Loading…</p>}
      {d && (
        <>
          {!['APPROVED', 'PROCESSED'].includes(d.run_status) && <div className="notice warn">Draft: the run is {d.run_status}, amounts may still change.</div>}
          <dl className="kv">
            <dt>Payslip no.</dt><dd>{d.payslip_number}</dd>
            <dt>Period</dt><dd>{d.start_date} – {d.end_date}</dd>
            <dt>Department</dt><dd>{d.employee.department}</dd>
            <dt>Position</dt><dd>{d.employee.position || '–'}</dd>
            <dt>Bank account</dt><dd>{d.employee.bank_account_masked || '–'}</dd>
            <dt>Payment</dt><dd>{d.payment_status}{d.payment_reference ? ` · ${d.payment_reference}` : ''}</dd>
          </dl>
          <Table rows={lines} columns={[
            { key: 'name', label: 'Line' }, { label: 'Type', render: (l) => l.kind.toLowerCase() }, { key: 'detail', label: 'Detail' },
            { label: `Amount (${d.currency})`, num: true, render: (l) => (l.kind === 'DEDUCTION' ? `− ${fmtMoney(l.amount)}` : fmtMoney(l.amount)) }]} />
          <dl className="kv">
            <dt>Gross pay</dt><dd>{fmtMoney(d.gross)} {d.currency}</dd>
            <dt>Deductions</dt><dd>{fmtMoney(d.deductions)} {d.currency}</dd>
            <dt><b>Net pay</b></dt><dd><b>{fmtMoney(d.net)} {d.currency}</b></dd>
          </dl>
        </>
      )}
    </Card>
  )
}
