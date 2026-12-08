import { useState } from 'react'
import { Card, Field, Notice, PW_HINT, Table, strongEnough, useAction, useLoad } from '../components/ui.jsx'

function Overview({ api }) {
  const users = useLoad(() => api.get('/users'))
  const depts = useLoad(() => api.get('/departments'))
  const logs = useLoad(() => api.get('/audit-logs?limit=200'))
  const denied = (logs.data || []).filter((l) => l.result !== 'SUCCESS')
  const n = (x) => (x.loading && !x.data ? '…' : x.data?.length ?? '–')
  return (
    <>
      <div className="grid">
        <Card title="Users"><p className="big">{n(users)}</p>
          <p className="muted">{(users.data || []).filter((u) => !u.is_active).length} deactivated</p></Card>
        <Card title="Departments"><p className="big">{n(depts)}</p>
          <p className="muted">{(depts.data || []).filter((d) => d.is_active).length} active</p></Card>
        <Card title="Recent failures / denials"><p className="big">{logs.loading && !logs.data ? '…' : denied.length}</p>
          <p className="muted">among the latest {(logs.data || []).length} audit events</p></Card>
      </div>
      <Notice error={users.error || depts.error || logs.error} />
      <Card title="Latest failures and denials">
        <Table loading={logs.loading} rows={denied.slice(0, 10)} empty="No failures or denials recorded." columns={[
          { label: 'Time (UTC)', render: (l) => l.time.replace('T', ' ').slice(0, 19) },
          { key: 'action', label: 'Action' }, { key: 'result', label: 'Result' },
          { label: 'Who', render: (l) => (l.user_id ? `user ${l.user_id} (${l.role})` : l.username_attempted || '') },
          { key: 'failure_reason', label: 'Reason' }, { key: 'source_ip', label: 'IP' }]} />
      </Card>
    </>
  )
}

// Forgot-password requests. The temporary password is encrypted server-side with the REQUESTER's RSA public key,
// so only their browser can read it; the fingerprint check stops someone requesting a reset for another account.
function ResetRequests({ api, onChange }) {
  const reqs = useLoad(() => api.get('/password-reset-requests'))
  const [sel, setSel] = useState(null)
  const [pw, setPw] = useState('')
  const [verified, setVerified] = useState(false)
  const [msg, act] = useAction()
  const [err, setErr] = useState(null)
  const close = () => { setSel(null); setPw(''); setVerified(false); setErr(null) }
  const approve = async (e) => {
    e.preventDefault()
    setErr(null)
    if (!verified) return setErr('Confirm the fingerprint with the user first (phone or in person).')
    if (!strongEnough(pw)) return setErr(`Password: ${PW_HINT}`)
    if (await act(() => api.post(`/password-reset-requests/${sel.id}/approve`, { password: pw, fingerprint_verified: true }),
      `Temporary password set for ${sel.username}. They can now collect it in their browser.`)) { close(); reqs.reload(); onChange() }
  }
  const reject = async (r) => {
    if (await act(() => api.post(`/password-reset-requests/${r.id}/reject`, {}), `Request from ${r.username} rejected.`)) reqs.reload()
  }
  if (!reqs.loading && !reqs.data?.length && !msg.ok) return null
  const fp = (f) => <code style={{ wordBreak: 'break-all' }}>{f.match(/.{1,4}/g).join(' ')}</code>
  return (
    <Card title="Password reset requests">
      <Notice error={err || msg.error || reqs.error} ok={!err && msg.ok} />
      {sel && (
        <form className="row wrap" onSubmit={approve} noValidate>
          <p>Ask <b>{sel.username}</b> to read their key fingerprint; it must be exactly {fp(sel.key_fingerprint)}</p>
          <label className="row"><input type="checkbox" checked={verified} onChange={(e) => setVerified(e.target.checked)} /> Fingerprint matches</label>
          <Field label="Temporary password"><input type="password" autoComplete="new-password" value={pw} onChange={(e) => setPw(e.target.value)} /></Field>
          <button disabled={msg.busy}>Assign</button>
          <button type="button" className="link" onClick={close}>Cancel</button>
        </form>
      )}
      <Table loading={reqs.loading} rows={reqs.data} empty="No pending requests." columns={[
        { key: 'username', label: 'User' },
        { label: 'Requested', render: (r) => r.created_at.replace('T', ' ').slice(0, 16) },
        { label: 'Key fingerprint', render: (r) => fp(r.key_fingerprint) },
        { label: 'Actions', render: (r) => api.can('user:update') && r.username !== api.user?.username && (<>
          <button className="small" onClick={() => { close(); setSel(r) }}>Assign temporary password</button>
          <button className="small" disabled={msg.busy} onClick={() => reject(r)}>Reject</button></>) },
      ]} />
    </Card>
  )
}

function Users({ api }) {
  const users = useLoad(() => api.get('/users'))
  const roles = useLoad(() => api.get('/roles'))
  const roleNames = (roles.data?.roles || []).map((r) => r.name)
  const [form, setForm] = useState({ username: '', password: '', role: 'HR_OFFICER', employee_number: '' })
  const [pwFor, setPwFor] = useState(null)
  const [newPw, setNewPw] = useState('')
  const [msg, act] = useAction()
  const [formErr, setFormErr] = useState(null)

  const create = async (e) => {
    e.preventDefault()
    setFormErr(null)
    if (!/^[A-Za-z0-9_.-]{3,100}$/.test(form.username)) return setFormErr('Username: 3–100 letters, digits, dot, dash or underscore.')
    if (!strongEnough(form.password)) return setFormErr(`Password: ${PW_HINT}`)
    if (form.role === 'EMPLOYEE' && !form.employee_number.trim()) return setFormErr('An employee-portal account needs the employee number (ask HR).')
    const { employee_number: num, ...rest } = form
    if (await act(() => api.post('/users', form.role === 'EMPLOYEE' ? { ...rest, employee_number: num.trim() } : rest), `User ${form.username} created. Give them the password securely.`)) {
      setForm({ ...form, username: '', password: '', employee_number: '' }); users.reload()
    }
  }
  const resetPw = async (e) => {
    e.preventDefault()
    setFormErr(null)
    if (!strongEnough(newPw)) return setFormErr(`Password: ${PW_HINT}`)
    if (await act(() => api.post(`/users/${pwFor.id}/reset-password`, { password: newPw }), `Temporary password set for ${pwFor.username}; their sessions were ended and they must change it at next sign-in.`)) {
      setPwFor(null); setNewPw('')
    }
  }
  const [mfaFor, setMfaFor] = useState(null) // two clicks: arm, then confirm
  const resetMfa = async (u) => {
    if (mfaFor !== u.id) return setMfaFor(u.id)
    setMfaFor(null)
    if (await act(() => api.post(`/users/${u.id}/reset-mfa`, {}), `Two-factor authentication removed for ${u.username}; their sessions were ended and they set it up again at next sign-in.`)) users.reload()
  }
  const changeRole = async (u, role) => {
    if (await act(() => api.patch(`/users/${u.id}`, { role }), `${u.username} is now ${role}`)) users.reload()
  }
  return (
    <>
      {api.can('user:create') && (
        <Card title="Create user">
          {roles.error && (<div className="row">
            <Notice error={`Could not load the role list: ${roles.error}`} />
            <button type="button" className="small" onClick={roles.reload}>Retry</button></div>)}
          <form className="row wrap" onSubmit={create} noValidate>
            <Field label="Username"><input required value={form.username} onChange={(e) => setForm({ ...form, username: e.target.value })} /></Field>
            <Field label="Initial password"><input type="password" autoComplete="new-password" required value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} /></Field>
            <Field label="Role">
              <select value={form.role} disabled={!roleNames.length} onChange={(e) => setForm({ ...form, role: e.target.value })}>
                {roleNames.map((r) => <option key={r}>{r}</option>)}
              </select></Field>
            {form.role === 'EMPLOYEE' && <Field label="Employee number *"><input value={form.employee_number} onChange={(e) => setForm({ ...form, employee_number: e.target.value })} /></Field>}
            <button disabled={msg.busy}>Create</button>
          </form>
          <p className="muted small">{PW_HINT}</p>
        </Card>
      )}
      {pwFor && (
        <Card title={`Reset password for ${pwFor.username}`}>
          <form className="row wrap" onSubmit={resetPw} noValidate>
            <Field label="New initial password"><input type="password" autoComplete="new-password" value={newPw} onChange={(e) => setNewPw(e.target.value)} /></Field>
            <button disabled={msg.busy}>Set password</button>
            <button type="button" className="link" onClick={() => { setPwFor(null); setNewPw('') }}>Cancel</button>
          </form>
        </Card>
      )}
      <Notice error={formErr || msg.error} ok={!formErr && msg.ok} />
      <ResetRequests api={api} onChange={users.reload} />
      <Card title="Accounts">
        <Notice error={users.error} />
        <Table loading={users.loading} rows={users.data} columns={[
          { key: 'username', label: 'Username' },
          { label: 'Role', render: (u) => (api.can('user:update') && u.id !== api.userId ? (
            <select aria-label={`Role of ${u.username}`} value={u.role} disabled={u.role === 'EMPLOYEE'} onChange={(e) => changeRole(u, e.target.value)}>
              {roleNames.filter((r) => r !== 'EMPLOYEE' || u.role === 'EMPLOYEE').map((r) => <option key={r}>{r}</option>)}</select>) : u.role) },
          { label: 'Last login', render: (u) => (u.last_login_at || '').replace('T', ' ').slice(0, 16) },
          { label: 'Active', render: (u) => (u.is_active ? 'yes' : 'no') + (u.must_change_password ? ' (temporary password)' : '') },
          { label: '2FA', render: (u) => (u.mfa_enabled ? 'on' : 'not set up') },
          { label: 'Actions', render: (u) => (
            <>
              {api.can('user:update') && u.id !== api.userId && (
                <button className="small" disabled={msg.busy} onClick={async () => { if (await act(() => api.patch(`/users/${u.id}`, { is_active: !u.is_active }), u.is_active ? `${u.username} deactivated` : `${u.username} activated`)) users.reload() }}>
                  {u.is_active ? 'Deactivate' : 'Activate'}</button>)}
              {api.can('user:update') && u.id !== api.userId && (
                <button className="small" onClick={() => setPwFor(u)}>Reset password</button>)}
              {api.can('user:reset_mfa') && u.id !== api.userId && u.mfa_enabled && (
                <button className="small" disabled={msg.busy} onClick={() => resetMfa(u)}>
                  {mfaFor === u.id ? 'Click again to reset 2FA' : 'Reset 2FA'}</button>)}
              {u.id === api.userId && <span className="muted small">(you)</span>}
            </>) },
        ]} />
      </Card>
    </>
  )
}

function Roles({ api }) {
  const roles = useLoad(() => api.get('/roles'))
  const [sel, setSel] = useState(null)
  const [msg, act] = useAction()
  const list = roles.data?.roles || []
  const role = list.find((r) => r.id === sel) || list.find((r) => r.name === api.user?.role) || list[0]
  const [draft, setDraft] = useState(null)
  const current = draft && draft.id === role?.id ? draft.perms : new Set(role?.permissions || [])
  const own = role && role.name === api.user?.role
  const toggle = (p) => {
    const next = new Set(current)
    next.has(p) ? next.delete(p) : next.add(p)
    setDraft({ id: role.id, perms: next })
  }
  const save = async () => {
    if (await act(() => api.put(`/roles/${role.id}/permissions`, { permissions: [...current] }), `Permissions of ${role.name} saved`)) {
      setDraft(null); roles.reload()
    }
  }
  return (
    <Card title="Roles and permissions">
      <Notice error={roles.error} />
      {roles.loading && !roles.data ? <p className="muted">Loading…</p> : (
        <>
          <Field label="Role">
            <select aria-label="Role to edit" value={role?.id ?? ''} onChange={(e) => { setSel(Number(e.target.value)); setDraft(null) }}>
              {list.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
            </select></Field>
          <div className="perm-grid">
            {(roles.data?.all_permissions || []).map((p) => (
              <label key={p}><input type="checkbox" disabled={own} checked={current.has(p)} onChange={() => toggle(p)} /> {p}</label>
            ))}
          </div>
          {own
            ? <p className="muted small">This is your own role. It cannot be edited by you (prevents self-escalation and lock-out).</p>
            : <p className="muted small">Changes take effect on each user's next request and are audit-logged with your signature.</p>}
          <button disabled={!api.can('role:update') || !role || own || !draft || msg.busy} onClick={save}>Save permissions</button>
          {draft && !own && <button type="button" className="link" onClick={() => setDraft(null)}>Discard changes</button>}
        </>
      )}
      <Notice {...msg} />
    </Card>
  )
}

function Departments({ api }) {
  const depts = useLoad(() => api.get('/departments'))
  const [form, setForm] = useState({ code: '', name: '' })
  const [edit, setEdit] = useState(null)
  const [msg, act] = useAction()
  const create = async (e) => {
    e.preventDefault()
    if (await act(() => api.post('/departments', { code: form.code.trim().toUpperCase(), name: form.name.trim() }), 'Department created')) {
      setForm({ code: '', name: '' }); depts.reload()
    }
  }
  const patch = async (d, body, text) => {
    if (await act(() => api.patch(`/departments/${d.id}`, body), text)) { setEdit(null); depts.reload() }
  }
  return (
    <>
      {api.can('department:create') && (
        <Card title="Add department">
          <form className="row wrap" onSubmit={create}>
            <Field label="Code"><input required value={form.code} maxLength={20} pattern="\S+" onChange={(e) => setForm({ ...form, code: e.target.value })} /></Field>
            <Field label="Name"><input required value={form.name} maxLength={150} onChange={(e) => setForm({ ...form, name: e.target.value })} /></Field>
            <button disabled={msg.busy}>Add</button>
          </form>
        </Card>
      )}
      <Notice {...msg} />
      <Card title="Departments"><Notice error={depts.error} />
        <Table loading={depts.loading} rows={depts.data} columns={[
          { key: 'code', label: 'Code' },
          { label: 'Name', render: (d) => (edit?.id === d.id ? (
            <form className="inline" onSubmit={(e) => { e.preventDefault(); patch(d, { name: edit.name.trim() }, 'Department renamed') }}>
              <input aria-label="New name" required value={edit.name} maxLength={150} onChange={(e) => setEdit({ ...edit, name: e.target.value })} />
              <button className="small">Save</button>
              <button type="button" className="small link" onClick={() => setEdit(null)}>Cancel</button>
            </form>) : d.name) },
          { label: 'Status', render: (d) => (d.is_active ? 'active' : 'inactive') },
          ...(api.can('department:update') ? [{ label: 'Actions', render: (d) => (
            <>
              <button className="small" onClick={() => setEdit({ id: d.id, name: d.name })}>Rename</button>
              <button className="small" onClick={() => patch(d, { is_active: !d.is_active }, d.is_active ? 'Department deactivated' : 'Department activated')}>
                {d.is_active ? 'Deactivate' : 'Activate'}</button>
            </>) }] : []),
        ]} /></Card>
    </>
  )
}

function Audit({ api }) {
  const [action, setAction] = useState('')
  const [result, setResult] = useState('')
  const qs = new URLSearchParams({ limit: '300', ...(action ? { action } : {}), ...(result ? { result } : {}) })
  const logs = useLoad(() => api.get(`/audit-logs?${qs}`), [action, result])
  return (
    <Card title="Audit log (read-only, append-only)">
      <div className="row wrap">
        <Field label="Action (exact, e.g. auth.login, access.denied)">
          <input value={action} onChange={(e) => setAction(e.target.value.trim())} /></Field>
        <Field label="Result">
          <select value={result} onChange={(e) => setResult(e.target.value)}>
            <option value="">any</option><option>SUCCESS</option><option>FAILURE</option><option>DENIED</option>
          </select></Field>
        <button className="small" onClick={logs.reload}>Refresh</button>
      </div>
      <Notice error={logs.error} />
      <Table loading={logs.loading} rows={logs.data} columns={[
        { label: 'Time (UTC)', render: (l) => l.time.replace('T', ' ').slice(0, 19) },
        { key: 'action', label: 'Action' }, { key: 'result', label: 'Result' },
        { label: 'User', render: (l) => (l.user_id ?? (l.username_attempted ? `“${l.username_attempted}”` : '')) },
        { key: 'role', label: 'Role' },
        { label: 'Record', render: (l) => (l.resource_type ? `${l.resource_type}#${l.resource_id}` : '') },
        { label: 'Details', render: (l) => (l.details ? JSON.stringify(l.details) : '') },
        { key: 'failure_reason', label: 'Reason' }, { key: 'source_ip', label: 'IP' },
        { label: 'Signed', render: (l) => (l.signed ? '✔' : '') },
      ]} />
    </Card>
  )
}

function Settings({ api }) {
  const st = useLoad(() => api.get('/settings'))
  const [draft, setDraft] = useState({})
  const [msg, act] = useAction()
  const save = async (k) => { if (await act(() => api.put(`/settings/${k}`, { value: draft[k] }), `${k} saved`)) { setDraft({ ...draft, [k]: undefined }); st.reload() } }
  return (
    <Card title="System settings (policy)">
      <p className="muted small">Each change is validated by the server and written to the audit log with your signature.</p>
      <Notice {...msg} error={msg.error || st.error} />
      <Table loading={st.loading} rows={(st.data || []).map((x) => ({ ...x, id: x.key }))} columns={[
        { key: 'key', label: 'Setting' }, { key: 'description', label: 'Meaning' },
        { label: 'Value', render: (x) => (
          <form className="inline" onSubmit={(e) => { e.preventDefault(); save(x.key) }}>
            <input aria-label={x.key} value={draft[x.key] ?? x.value} onChange={(e) => setDraft({ ...draft, [x.key]: e.target.value })} />
            <button className="small" disabled={msg.busy || draft[x.key] === undefined || draft[x.key] === x.value}>Save</button>
          </form>) },
        { key: 'default', label: 'Default' }]} />
    </Card>
  )
}

export const sections = () => ({ Overview, Users, 'Roles & permissions': Roles, Departments, Settings, 'Audit log': Audit })
