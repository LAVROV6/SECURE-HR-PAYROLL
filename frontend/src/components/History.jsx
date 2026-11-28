import { Card, Notice, Table, useLoad } from './ui.jsx'

const BADGE = { APPROVED: 'ok', PROCESSED: 'ok', REJECTED: 'err', CANCELLED: 'warn', CREATED: 'info', MODIFIED: 'info', SUBMITTED: 'info' }
export const Badge = ({ s }) => <span className={`badge ${BADGE[s] || ({ ACTIVE: 'ok', PENDING: 'warn', CALCULATED: 'warn' }[s] || '')}`}>{s}</span>

// Approval / modification history of one workflow item.
export default function History({ api, path, title = 'History', onClose }) {
  const h = useLoad(() => api.get(path), [path])
  return (
    <Card>
      <div className="card-head"><h3>{title}</h3>{onClose && <button className="small ghost" onClick={onClose}>Close</button>}</div>
      <Notice error={h.error} />
      <Table loading={h.loading} rows={h.data} empty="No history." columns={[
        { label: 'When (UTC)', render: (e) => e.at.replace('T', ' ').slice(0, 19) },
        { label: 'Action', render: (e) => <Badge s={e.action} /> },
        { label: 'Level', render: (e) => e.level ?? '' }, { key: 'actor', label: 'By' },
        { key: 'comment', label: 'Comment' }]} />
    </Card>
  )
}
