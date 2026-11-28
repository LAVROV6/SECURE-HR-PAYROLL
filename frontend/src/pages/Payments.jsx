import { useState } from 'react'
import { Card, Field, Notice, Pager, Table, fmtMoney, useAction, useLoad } from '../components/ui.jsx'

const LIMIT = 25
const BADGE = { PENDING: 'warn', PAID: 'ok', FAILED: 'err' }

// "reference, amount[, bank reference]" per line; commas, semicolons or tabs.
export function parseStatement(text) {
  const lines = [], errors = []
  text.split(/\r?\n/).forEach((raw, i) => {
    const line = raw.trim()
    if (!line || /^reference/i.test(line)) return
    const [reference, amount, bank] = line.split(/[,;\t]/).map((x) => x.trim())
    if (!reference || !/^-?\d+(\.\d{1,2})?$/.test(amount || '')) errors.push(`line ${i + 1}: expected "reference, amount[, bank reference]"`)
    else lines.push({ reference, amount, ...(bank ? { bank_reference: bank } : {}) })
  })
  return { lines, errors }
}

export default function Payments({ api }) {
  const runs = useLoad(() => api.get('/payroll/runs'))
  const processed = (runs.data || []).filter((r) => r.status === 'PROCESSED')
  const [runId, setRunId] = useState('')
  const [status, setStatus] = useState('')
  const [q, setQ] = useState('')
  const [offset, setOffset] = useState(0)
  const qs = new URLSearchParams({ limit: LIMIT, offset, ...(runId ? { run_id: runId } : {}), ...(status ? { status } : {}), ...(q.trim() ? { q: q.trim() } : {}) })
  const list = useLoad(() => api.get(`/payments?${qs}`), [qs.toString()])
  const sum = useLoad(() => (runId ? api.get(`/payroll/runs/${runId}/payment-summary`) : Promise.resolve(null)), [runId])
  const [edit, setEdit] = useState(null)
  const [stmt, setStmt] = useState('')
  const [result, setResult] = useState(null)
  const [msg, act] = useAction()
  const [err, setErr] = useState(null)
  const reload = () => { list.reload(); sum.reload() }
  const s = sum.data
  const saveEdit = async (e) => {
    e.preventDefault()
    setErr(null)
    if (edit.mode === 'paid' && !/^[A-Za-z0-9._/-]{3,60}$/.test(edit.value)) return setErr('Bank reference: 3–60 letters, digits, . _ / -')
    if (edit.mode === 'failed' && edit.value.trim().length < 3) return setErr('Give a reason (at least 3 characters).')
    const path = `/payments/${edit.p.id}/${edit.mode === 'paid' ? 'mark-paid' : 'mark-failed'}`
    const body = edit.mode === 'paid' ? { bank_reference: edit.value } : { reason: edit.value.trim() }
    if (await act(() => api.post(path, body), edit.mode === 'paid' ? `${edit.p.reference} marked paid` : `${edit.p.reference} marked failed`)) { setEdit(null); reload() }
  }
  const reconcile = async () => {
    setErr(null); setResult(null)
    const { lines, errors } = parseStatement(stmt)
    if (errors.length) return setErr(errors.slice(0, 3).join('; '))
    if (!lines.length) return setErr('Paste at least one statement line.')
    const r = await act(() => api.post('/payments/reconcile', { lines }), 'Statement processed')
    if (r) { setResult(r); reload() }
  }
  const manage = api.can('payment:manage')
  return (
    <>
      <div className="toolbar">
        <Field label="Payroll run"><select value={runId} onChange={(e) => { setRunId(e.target.value); setOffset(0) }}>
          <option value="">all processed runs</option>{processed.map((r) => <option key={r.id} value={r.id}>{r.period_label} (#{r.id})</option>)}</select></Field>
        {runId && manage && <button className="secondary" disabled={msg.busy} onClick={() => act(() => api.download(`/payroll/runs/${runId}/payments/xlsx`, 'bank_transfers.xlsx'), 'Bank transfer file downloaded')}>Download bank transfer file</button>}
      </div>
      {s && (
        <div className="grid">
          <div className="stat"><div className="label">Payments</div><div className="value">{s.count}</div><div className="hint">{s.paid} paid · {s.pending} pending · {s.failed} failed</div></div>
          <div className="stat"><div className="label">Paid</div><div className="value">{fmtMoney(s.paid_amount)}</div><div className="hint">of {fmtMoney(s.total)}</div></div>
          <div className="stat"><div className="label">Outstanding</div><div className="value">{fmtMoney(s.outstanding)}</div><div className="hint">pending + failed</div></div>
          <div className="stat"><div className="label">Reconciled</div><div className="value">{s.reconciled}/{s.count}</div><div className="hint">matched to the bank statement</div></div>
        </div>)}
      <Notice error={err || msg.error} ok={!err && msg.ok} />
      {edit && (
        <Card title={`${edit.mode === 'paid' ? 'Mark paid' : 'Mark failed'}: ${edit.p.reference}`}>
          <form className="row wrap" onSubmit={saveEdit}>
            <Field label={edit.mode === 'paid' ? 'Bank transaction reference *' : 'Reason *'}><input autoFocus value={edit.value} onChange={(e) => setEdit({ ...edit, value: e.target.value })} /></Field>
            <button className={edit.mode === 'failed' ? 'danger' : ''} disabled={msg.busy}>Save</button>
            <button type="button" className="link" onClick={() => setEdit(null)}>Cancel</button>
          </form>
        </Card>)}
      <Card title="Payments">
        <div className="toolbar">
          <Field label="Search (reference, employee no., surname, bank ref.)"><input value={q} onChange={(e) => { setQ(e.target.value); setOffset(0) }} /></Field>
          <Field label="Status"><select value={status} onChange={(e) => { setStatus(e.target.value); setOffset(0) }}><option value="">any</option>{Object.keys(BADGE).map((x) => <option key={x}>{x}</option>)}</select></Field>
        </div>
        <Notice error={list.error} />
        <Table loading={list.loading} rows={list.data?.items} empty="No payments (payments are created when a run is processed)." columns={[
          { key: 'reference', label: 'Reference' }, { key: 'employee', label: 'Employee' }, { key: 'bank_account_masked', label: 'Account' },
          { label: 'Amount', num: true, render: (p) => fmtMoney(p.amount) },
          { label: 'Status', render: (p) => <span className={`badge ${BADGE[p.status]}`}>{p.status}</span> },
          { key: 'bank_reference', label: 'Bank ref.' }, { label: 'Reconciled', render: (p) => (p.reconciled ? '✔' : '') },
          { key: 'failure_reason', label: 'Failure' },
          ...(manage ? [{ label: '', render: (p) => (<>
            {p.status !== 'PAID' && <button className="small" onClick={() => setEdit({ p, mode: 'paid', value: '' })}>Mark paid</button>}
            {!p.reconciled && p.status !== 'FAILED' && <button className="small ghost" onClick={() => setEdit({ p, mode: 'failed', value: '' })}>Mark failed</button>}</>) }] : [])]} />
        <Pager total={list.data?.total} limit={LIMIT} offset={offset} onChange={setOffset} />
      </Card>
      {manage && (
        <Card title="Bank reconciliation">
          <p className="muted small">Paste the bank statement: one line per transfer, <code>reference, amount, bank reference (optional)</code>.
            A line is accepted only if the reference exists and the amount equals the net pay exactly; everything else is listed below and nothing is changed for it.</p>
          <Field label="Statement lines"><textarea value={stmt} rows={5} placeholder="PAY-2026-11-R0001-E00001, 5400.25, TRX-889921" onChange={(e) => setStmt(e.target.value)} /></Field>
          <button disabled={msg.busy} onClick={reconcile}>Reconcile</button>
          {result && (
            <div>
              <div className="notice ok">{result.summary.matched} matched · {result.summary.already_reconciled} already reconciled · {result.summary.amount_mismatch} amount mismatch · {result.summary.unknown_reference} unknown · {result.summary.duplicate_in_statement} duplicate</div>
              {result.amount_mismatch.length > 0 && <Table rows={result.amount_mismatch.map((m) => ({ ...m, id: m.reference }))} columns={[
                { key: 'reference', label: 'Mismatch: reference' }, { label: 'Expected', num: true, render: (m) => fmtMoney(m.expected) }, { label: 'Statement', num: true, render: (m) => fmtMoney(m.statement) }]} />}
              {result.unknown_reference.length > 0 && <div className="notice warn">Unknown references: {result.unknown_reference.join(', ')}</div>}
            </div>)}
        </Card>)}
    </>
  )
}
