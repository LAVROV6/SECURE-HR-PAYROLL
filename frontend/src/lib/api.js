import {
  exportPublicPem, generateKeyPair, importServerKey, pemFingerprint, signRequest, verifyResponse,
} from './signing.js'

const FRIENDLY = {
  401: 'Your session has ended or the credentials are wrong. Please sign in again.',
  403: 'You do not have permission to do this.',
  404: 'The record was not found (it may have been removed).',
  429: 'Too many attempts. Wait a minute and try again.',
  500: 'The server hit an internal error. The action was not completed.',
  503: 'The server cannot reach its database right now.',
}

// Turns FastAPI/pydantic error bodies into one readable sentence.
function describe(status, detail) {
  if (Array.isArray(detail)) {
    return detail.map((d) => {
      const field = (d.loc || []).filter((x) => x !== 'body').join('.')
      const msg = String(d.msg || '').replace(/^Value error, /, '')
      return field ? `${field.replaceAll('_', ' ')}: ${msg}` : msg
    }).join('; ')
  }
  if (typeof detail === 'string' && detail && !['Forbidden', 'Not authenticated'].includes(detail)) return detail
  return FRIENDLY[status] || `Request failed (HTTP ${status})`
}

export class ApiError extends Error {
  constructor(status, detail) {
    super(describe(status, detail))
    this.status = status
  }
}

const NETWORK = 'Cannot reach the server. Check that the backend is running and the network/firewall allows it.'
async function send(url, init) {
  try {
    return await fetch(url, init)
  } catch {
    throw new ApiError(0, NETWORK)
  }
}
export class SignatureError extends Error {}

const enc = new TextEncoder()
const decodeJwt = (t) => JSON.parse(atob(t.split('.')[1].replace(/-/g, '+').replace(/_/g, '/')))

export class ApiClient {
  constructor(base = '', { pinSha256 = '', onSessionLost = () => {} } = {}) {
    Object.assign(this, { base, pinSha256, onSessionLost })
    this.inflight = new Set() // signed requests still waiting for their response (see logout)
    this.reset()
  }

  reset() {
    this.access = this.refresh = this.keyPair = this.keyId = null
    this.userId = null
    this.user = null
    this.refreshing = null
    this.closing = false
  }

  async init() {
    if (this.serverKey) return
    const r = await send(`${this.base}/api/v1/auth/server-key`)
    if (!r.ok) throw new ApiError(r.status)
    const { public_key_pem: pem } = await r.json()
    if (this.pinSha256 && (await pemFingerprint(pem)) !== this.pinSha256.toLowerCase()) {
      throw new SignatureError('Server public key does not match the pinned fingerprint')
    }
    this.serverKey = await importServerKey(pem)
  }

  async plain(path, { method = 'POST', body, token } = {}) {
    const res = await send(`${this.base}/api/v1${path}`, {
      method,
      headers: { 'Content-Type': 'application/json', ...(token ? { Authorization: `Bearer ${token}` } : {}) },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
    const data = await res.json().catch(() => ({}))
    if (!res.ok) throw new ApiError(res.status, data.detail)
    return data
  }

  // ---- login, factor 1: username + password -> short-lived token for the second factor (no session yet) ----
  async login(username, password) {
    await this.init()
    const d = await this.plain('/auth/login', { body: { username, password } })
    return { mfaToken: d.mfa_token, mfaEnrolled: !!d.mfa_enrolled }
  }

  // first sign-in only: the server creates the TOTP secret for the authenticator app
  async mfaSetup(mfaToken) {
    return this.plain('/auth/mfa/setup', { body: { mfa_token: mfaToken } })
  }

  // ---- login, factor 2: 6-digit TOTP code (or a recovery code), then a per-session RSA signing key ----
  async mfaVerify(mfaToken, { code, recoveryCode } = {}) {
    const d = await this.plain('/auth/mfa/verify', {
      body: { mfa_token: mfaToken, ...(code ? { code } : {}), ...(recoveryCode ? { recovery_code: recoveryCode } : {}) },
    })
    this.access = d.access_token
    this.refresh = d.refresh_token
    this.userId = Number(decodeJwt(this.access).sub)
    // fresh non-extractable RSA key for this session, registered with the server
    this.keyPair = await generateKeyPair()
    const reg = await this.plain('/auth/keys', {
      token: this.access,
      body: { public_key_pem: await exportPublicPem(this.keyPair.publicKey), device_label: 'browser session' },
    })
    this.keyId = reg.key_id
    this.user = { id: this.userId, role: d.role, username: d.username, permissions: d.permissions,
      mustChangePassword: !!d.must_change_password,
      recoveryCodes: d.recovery_codes || null, recoveryCodesLeft: d.recovery_codes_left ?? null }
    return this.user
  }

  can(perm) {
    return !!this.user?.permissions.includes(perm)
  }

  // ---- signed request / verified response ----
  request(method, path, body, retry = true, raw = false) {
    const p = this.signedRequest(method, path, body, retry, raw)
    this.inflight.add(p)
    const done = () => this.inflight.delete(p)
    p.then(done, done)
    return p
  }

  async signedRequest(method, path, body, retry, raw) {
    const url = new URL(`/api/v1${path}`, this.base || globalThis.location?.origin || 'http://localhost')
    const target = this.base ? `${this.base}${url.pathname}${url.search}` : `${url.pathname}${url.search}`
    const bodyStr = body === undefined ? '' : JSON.stringify(body)
    const bodyBytes = enc.encode(bodyStr)
    const { ts, nonce, signature } = await signRequest(this.keyPair.privateKey, {
      method, pathQuery: `${url.pathname}${url.search}`, bodyBytes, userId: this.userId,
    })
    const res = await send(target, {
      method,
      headers: {
        'Content-Type': 'application/json', Authorization: `Bearer ${this.access}`,
        'X-Key-Id': this.keyId, 'X-Timestamp': ts, 'X-Nonce': nonce, 'X-Signature': signature,
      },
      body: bodyStr === '' ? undefined : bodyStr,
    })
    const bytes = new Uint8Array(await res.arrayBuffer())
    const ok = await verifyResponse(this.serverKey, {
      status: res.status, bodyBytes: bytes, nonce, signature: res.headers.get('x-server-signature'),
    })
    if (!ok) throw new SignatureError('Response failed server signature verification and was discarded')
    const isJson = (res.headers.get('content-type') || '').includes('json')
    if (raw && res.ok && !isJson) {
      const cd = res.headers.get('content-disposition') || ''
      return { bytes, contentType: res.headers.get('content-type'), filename: (cd.match(/filename="([^"]+)"/) || [])[1] }
    }
    const data = bytes.length && isJson ? JSON.parse(new TextDecoder().decode(bytes)) : null
    if (res.status === 401 && this.closing) throw new ApiError(res.status, data?.detail) // signing out: expected
    if (res.status === 401 && retry && (await this.tryRefresh())) return this.signedRequest(method, path, body, false, raw)
    if (res.status === 401) this.onSessionLost()
    if (!res.ok) throw new ApiError(res.status, data?.detail)
    return data
  }

  // One refresh at a time. Refresh tokens are single-use and the server treats a second use of the same token as
  // theft (it then ends every session of the user), so parallel requests that all get 401 - e.g. when the
  // 15-minute access token expires while a page loads several lists - must share ONE refresh call.
  tryRefresh() {
    if (!this.refreshing) {
      this.refreshing = (async () => {
        try {
          const d = await this.plain('/auth/refresh', { body: { refresh_token: this.refresh } })
          this.access = d.access_token
          this.refresh = d.refresh_token
          return true
        } catch {
          return false
        }
      })().finally(() => { this.refreshing = null })
    }
    return this.refreshing
  }

  get = (p) => this.request('GET', p)
  post = (p, b = {}) => this.request('POST', p, b)
  patch = (p, b) => this.request('PATCH', p, b)
  put = (p, b) => this.request('PUT', p, b)
  del = (p) => this.request('DELETE', p)

  // Downloads a file (PDF / Excel) through the signed + verified channel and hands it to the browser.
  async download(path, fallbackName = 'download') {
    const f = await this.request('GET', path, undefined, true, true)
    const url = URL.createObjectURL(new Blob([f.bytes], { type: f.contentType || 'application/octet-stream' }))
    const a = Object.assign(document.createElement('a'), { href: url, download: f.filename || fallbackName })
    document.body.appendChild(a); a.click(); a.remove()
    setTimeout(() => URL.revokeObjectURL(url), 10000)
    return f.filename || fallbackName
  }

  async logout() {
    // Let requests the page already sent finish first (at most 5 s): revoking the signing key under them would
    // turn them into 401s, logged by the server as signature.invalid.
    this.closing = true
    await Promise.race([Promise.allSettled([...this.inflight]), new Promise((r) => setTimeout(r, 5000))])
    try {
      if (this.keyId) await this.plain(`/auth/keys/${this.keyId}/revoke`, { token: this.access })
      await this.plain('/auth/logout', { token: this.access })
    } catch { /* best effort */ }
    this.reset()
  }
}
