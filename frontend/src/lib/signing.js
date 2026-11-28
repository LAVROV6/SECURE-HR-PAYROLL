// WebCrypto helpers. Runs in browsers and in Node 20+ (globalThis.crypto) so it can be tested end to end.
const subtle = globalThis.crypto.subtle
const ALG = { name: 'RSASSA-PKCS1-v1_5', hash: 'SHA-256' }
const enc = new TextEncoder()

export const toB64 = (buf) => {
  let s = ''
  new Uint8Array(buf).forEach((b) => { s += String.fromCharCode(b) })
  return btoa(s)
}
export const fromB64 = (b64) => Uint8Array.from(atob(b64), (c) => c.charCodeAt(0))
export const toHex = (buf) => [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, '0')).join('')
export const sha256Hex = async (bytes) => toHex(await subtle.digest('SHA-256', bytes))

// The private key is created NON-extractable: scripts can use it to sign but cannot read it out.
export async function generateKeyPair() {
  return subtle.generateKey(
    { name: ALG.name, modulusLength: 2048, publicExponent: new Uint8Array([1, 0, 1]), hash: ALG.hash },
    false,
    ['sign', 'verify'],
  )
}

export async function exportPublicPem(publicKey) {
  const b64 = toB64(await subtle.exportKey('spki', publicKey))
  return `-----BEGIN PUBLIC KEY-----\n${b64.match(/.{1,64}/g).join('\n')}\n-----END PUBLIC KEY-----\n`
}

export async function importServerKey(pem) {
  const b64 = pem.replace(/-----[A-Z ]+-----/g, '').replace(/\s+/g, '')
  return subtle.importKey('spki', fromB64(b64), ALG, false, ['verify'])
}

export const pemFingerprint = async (pem) => sha256Hex(enc.encode(pem))

// METHOD \n path?query \n timestamp \n nonce \n sha256(body) \n user_id   (must match the backend exactly)
export async function signRequest(privateKey, { method, pathQuery, bodyBytes, userId }) {
  const ts = String(Math.floor(Date.now() / 1000))
  const nonce = crypto.randomUUID().replaceAll('-', '')
  const msg = [method, pathQuery, ts, nonce, await sha256Hex(bodyBytes), String(userId)].join('\n')
  const sig = await subtle.sign(ALG.name, privateKey, enc.encode(msg))
  return { ts, nonce, signature: toB64(sig) }
}

// status \n sha256(body) \n request nonce
export async function verifyResponse(serverKey, { status, bodyBytes, nonce, signature }) {
  if (!signature) return false
  const msg = `${status}\n${await sha256Hex(bodyBytes)}\n${nonce}`
  try {
    return await subtle.verify(ALG.name, serverKey, fromB64(signature), enc.encode(msg))
  } catch {
    return false
  }
}
