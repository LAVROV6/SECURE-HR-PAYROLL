// End-to-end check of the BROWSER signing code (src/lib) against a running backend.
// Usage: BASE=http://127.0.0.1:8000 PW=... node scripts/e2e.mjs
import assert from 'node:assert/strict'
import { createHmac } from 'node:crypto'
import { ApiClient, ApiError } from '../src/lib/api.js'
import { signRequest, verifyResponse } from '../src/lib/signing.js'

const BASE = process.env.BASE || 'http://127.0.0.1:8000'
const PW = process.env.PW
let step = 0
const ok = (msg) => console.log(`PASS ${++step}. ${msg}`)

// RFC 6238 TOTP (SHA-1, 6 digits, 30 s), as an authenticator app computes it
const TOTP = {}
function base32(s) {
  const A = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567'; let bits = ''
  for (const c of s.replace(/=+$/, '')) bits += A.indexOf(c).toString(2).padStart(5, '0')
  return Buffer.from(bits.match(/.{8}/g).map((b) => parseInt(b, 2)))
}
function totp(username) {
  const t = TOTP[username]; const now = Math.floor(Date.now() / 30000)
  const step = Math.max(now, t.last + 1); t.last = step
  const msg = Buffer.alloc(8); msg.writeBigUInt64BE(BigInt(step))
  const d = createHmac('sha1', base32(t.secret)).update(msg).digest(); const o = d[d.length - 1] & 15
  return String((d.readUInt32BE(o) & 0x7fffffff) % 1e6).padStart(6, '0')
}

async function loggedIn(username) {
  const api = new ApiClient(BASE)
  const f1 = await api.login(username, PW)
  assert.ok(f1.mfaToken && !api.access, 'password alone gives no session')
  if (!f1.mfaEnrolled) TOTP[username] = { secret: (await api.mfaSetup(f1.mfaToken)).secret, last: 0 }
  await rejects(api.mfaVerify(f1.mfaToken, { code: '12345x' }), 401)
  const u = await api.mfaVerify(f1.mfaToken, { code: totp(username) })
  assert.equal(u.username, username)
  assert.ok(api.keyId, 'RSA signing key registered')
  return api
}
const rejects = async (p, status) => {
  try { await p } catch (e) { assert.ok(e instanceof ApiError, String(e)); assert.equal(e.status, status); return }
  assert.fail('expected rejection')
}

const admin = await loggedIn('admin1')
ok('admin: password + TOTP second factor (wrong code refused), key registered, tokens issued')
const hr = await loggedIn('hr1')
const fin = await loggedIn('fin1')
const fin2 = await loggedIn('fin2')

assert.equal((await admin.get('/me')).role, 'ADMIN')
ok('signed GET accepted and server response signature verified in the browser code path')

const dept = await admin.post('/departments', { code: 'CS', name: 'Computer Science' })
const emp = await hr.post('/employees', {
  employee_number: 'E100', first_name: 'Ada', last_name: 'Lovelace', category: 'ACADEMIC',
  department_id: dept.id, national_id: 'NID-777', bank_account: 'ACC-555',
})
assert.equal((await hr.get(`/employees/${emp.id}`)).national_id, 'NID-777')
assert.equal('bank_account' in (await hr.get(`/employees/${emp.id}`)), false)
assert.equal((await fin.get(`/employees/${emp.id}`)).bank_account, 'ACC-555')
ok('HR sees national ID but not bank account; Finance the reverse')

await rejects(hr.get('/payroll/runs'), 403)
await rejects(admin.get('/employees'), 403)
await rejects(fin.post('/employees', { employee_number: 'X' }), 403)
ok('forbidden role/endpoint combinations return 403 through the signed client')

const rate = await fin.post(`/employees/${emp.id}/salary-rates`, { amount: '5000.00', effective_from: '2026-01-01' })
assert.equal(rate.status, 'PENDING')
await rejects(fin.post(`/salary-rates/${rate.id}/approve`, {}), 403)
assert.equal((await fin2.post(`/salary-rates/${rate.id}/approve`, {})).status, 'ACTIVE')
await fin.post(`/employees/${emp.id}/pay-items`, { kind: 'ALLOWANCE', name: 'Housing', amount: '300.50' })
const run = await fin.post('/payroll/runs', {
  period_label: '2026-11', start_date: '2026-11-01', end_date: '2026-11-30', idempotency_key: crypto.randomUUID(),
})
assert.equal(run.total_net, '5300.50')
await rejects(fin.post(`/payroll/runs/${run.id}/approve`), 403)
assert.equal((await fin2.post(`/payroll/runs/${run.id}/approve`)).status, 'APPROVED')
assert.equal((await fin.post(`/payroll/runs/${run.id}/process`)).status, 'PROCESSED')
ok('payroll: salary change needs a 2nd officer; creator cannot approve the run; second officer approves; processed')

// ---- tamper tests with hand-built requests ----
const signedFetch = async (api, { method, path, body, mutateBody, nonce }) => {
  const bodyBytes = new TextEncoder().encode(body ?? '')
  const s = await signRequest(api.keyPair.privateKey, { method, pathQuery: path, bodyBytes, userId: api.userId })
  const res = await fetch(BASE + path, {
    method,
    headers: {
      'Content-Type': 'application/json', Authorization: `Bearer ${api.access}`, 'X-Key-Id': api.keyId,
      'X-Timestamp': s.ts, 'X-Nonce': nonce ?? s.nonce, 'X-Signature': s.signature,
    },
    body: (mutateBody ?? body) || undefined,
  })
  return res.status
}
const good = JSON.stringify({ code: 'MATH', name: 'Mathematics' })
assert.equal(await signedFetch(admin, { method: 'POST', path: '/api/v1/departments', body: good }), 201)
assert.equal(await signedFetch(admin, { method: 'POST', path: '/api/v1/departments', body: good,
  mutateBody: JSON.stringify({ code: 'MATH2', name: 'Mathematics!' }) }), 401)
ok('request whose body was altered after signing is rejected (401)')

const bodyBytes = new Uint8Array(0)
const s = await signRequest(admin.keyPair.privateKey, { method: 'GET', pathQuery: '/api/v1/departments', bodyBytes, userId: admin.userId })
const hdr = { Authorization: `Bearer ${admin.access}`, 'X-Key-Id': admin.keyId, 'X-Timestamp': s.ts, 'X-Nonce': s.nonce, 'X-Signature': s.signature }
assert.equal((await fetch(BASE + '/api/v1/departments', { headers: hdr })).status, 200)
assert.equal((await fetch(BASE + '/api/v1/departments', { headers: hdr })).status, 401)
ok('replaying an identical signed request is rejected (401)')

const nonce = 'abc123'
const sg = await signRequest(admin.keyPair.privateKey, { method: 'GET', pathQuery: '/api/v1/departments', bodyBytes, userId: admin.userId })
const r = await fetch(BASE + '/api/v1/departments', { headers: { Authorization: `Bearer ${admin.access}`, 'X-Key-Id': admin.keyId, 'X-Timestamp': sg.ts, 'X-Nonce': sg.nonce, 'X-Signature': sg.signature } })
const raw = new Uint8Array(await r.arrayBuffer())
const sig = r.headers.get('x-server-signature')
assert.equal(await verifyResponse(admin.serverKey, { status: 200, bodyBytes: raw, nonce: sg.nonce, signature: sig }), true)
const altered = new TextEncoder().encode(new TextDecoder().decode(raw).replace('Computer', 'Computar'))
assert.equal(await verifyResponse(admin.serverKey, { status: 200, bodyBytes: altered, nonce: sg.nonce, signature: sig }), false)
assert.equal(await verifyResponse(admin.serverKey, { status: 200, bodyBytes: raw, nonce, signature: sig }), false)
ok('genuine response verifies; altered body and wrong-nonce replay of a response both fail')

const audit = await admin.get('/audit-logs?limit=200')
assert.ok(audit.some((a) => a.action === 'signature.invalid'))
assert.ok(audit.some((a) => a.action === 'signature.replay'))
assert.ok(audit.some((a) => a.action === 'payroll_run.approve' && a.signed))
assert.equal(JSON.stringify(audit).includes('5000'), false)
ok('audit log shows signature.invalid, signature.replay and signed approvals, with no salary amounts')

const roles = await admin.get('/roles')
assert.ok(roles.roles.length === 4 && roles.all_permissions.includes('payroll_run:approve'))
const stale = { access: hr.access, keyId: hr.keyId, keyPair: hr.keyPair, userId: hr.userId }
assert.equal(await signedFetch(stale, { method: 'GET', path: '/api/v1/departments' }), 200)
await hr.logout()
assert.equal(await signedFetch(stale, { method: 'GET', path: '/api/v1/departments' }), 401)
ok('roles endpoint returns the permission catalogue; after logout the old signed session no longer works (401)')
// Session robustness: parallel 401s must share one refresh (refresh tokens are single-use; reusing one
// is treated as theft and ends every session), and signing out must not cut requests that are still running.
let lost = 0
const fin3 = await loggedIn('fin2')
fin3.onSessionLost = () => { lost += 1 }
// two 401s handled at the same moment (what real network latency produces) start two refreshes together
assert.deepEqual(await Promise.all([fin3.tryRefresh(), fin3.tryRefresh()]), [true, true])
fin3.access = fin3.access.slice(0, -4) + 'AAAA' // as if the 15-minute access token had just expired
const lists = await Promise.all(['/employees', '/payroll/runs', '/departments', '/approvals/pending'].map((p) => fin3.get(p)))
assert.ok(lists.every(Boolean) && lost === 0, 'parallel requests survived the refresh')
assert.ok(Array.isArray(await fin3.get('/departments')), 'session still valid after the shared refresh')
ok('simultaneous refreshes share ONE call (no token-reuse alarm); parallel requests with an expired token survive')

const countInvalid = async () => (await admin.get('/audit-logs?limit=500')).filter((a) => a.action === 'signature.invalid').length
const before = await countInvalid()
const pending = ['/employees', '/payroll/runs', '/departments'].map((p) => fin3.get(p).catch((e) => e))
await fin3.logout()
const results = await Promise.all(pending)
assert.ok(results.every((x) => !(x instanceof Error)), 'requests sent before sign-out completed normally')
assert.equal(await countInvalid(), before, 'no signature.invalid caused by signing out')
assert.equal(lost, 0)
ok('signing out waits for running requests: they complete, and no signature.invalid is logged')
console.log(`\nAll ${step} end-to-end checks passed against ${BASE}`)
