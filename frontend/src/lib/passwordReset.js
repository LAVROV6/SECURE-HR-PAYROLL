// Forgot-password receiving side. The browser makes an RSA-OAEP (SHA-256, 2048-bit) key pair; only the public
// key goes to the server. The private key is NON-extractable and kept in IndexedDB until the admin's answer
// arrives, so the temporary password can only be decrypted in this browser.
import { exportPublicPem, fromB64 } from './signing.js'

const subtle = globalThis.crypto.subtle
const OAEP = { name: 'RSA-OAEP', hash: 'SHA-256' }
const DB = 'hr-password-reset'
const STORE = 'pending'

function idb(mode, fn) {
  return new Promise((resolve, reject) => {
    const open = indexedDB.open(DB, 1)
    open.onupgradeneeded = () => open.result.createObjectStore(STORE)
    open.onerror = () => reject(open.error)
    open.onsuccess = () => {
      const tx = open.result.transaction(STORE, mode)
      const req = fn(tx.objectStore(STORE))
      tx.oncomplete = () => { open.result.close(); resolve(req?.result) }
      tx.onerror = () => reject(tx.error)
    }
  })
}

export const loadPending = () => idb('readonly', (s) => s.get('current'))
export const clearPending = () => idb('readwrite', (s) => s.delete('current'))

// Sends the request and remembers {username, requestId, fingerprint, privateKey} for later collection.
export async function startReset(api, username) {
  const keys = await subtle.generateKey(
    { ...OAEP, modulusLength: 2048, publicExponent: new Uint8Array([1, 0, 1]) }, false, ['encrypt', 'decrypt'])
  const d = await api.plain('/auth/password-reset', {
    body: { username, public_key_pem: await exportPublicPem(keys.publicKey) },
  })
  const pending = { username, requestId: d.request_id, fingerprint: d.key_fingerprint, privateKey: keys.privateKey }
  await idb('readwrite', (s) => s.put(pending, 'current'))
  return pending
}

// Returns {status} or {status: 'APPROVED', password} after decrypting with the stored private key.
export async function checkReset(api, pending) {
  const d = await api.plain('/auth/password-reset/status', { body: { request_id: pending.requestId } })
  if (d.status !== 'APPROVED') return { status: d.status }
  const plain = await subtle.decrypt(OAEP, pending.privateKey, fromB64(d.encrypted_password))
  return { status: d.status, password: new TextDecoder().decode(plain) }
}
