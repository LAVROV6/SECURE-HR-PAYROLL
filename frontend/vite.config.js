import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// The browser only talks to this server; /api is forwarded (proxied) to the backend, so no CORS is needed.
// Two-computer demo (computer 2):  BACKEND_URL=https://<computer-1-ip>:8443 NODE_EXTRA_CA_CERTS=./ca.pem npm run dev
// The proxy VERIFIES the backend's TLS certificate against ca.pem (secure: true); a wrong or
// self-signed certificate makes every API call fail instead of silently falling back to plaintext.
const target = process.env.BACKEND_URL || 'http://127.0.0.1:8000'

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: { '/api': { target, secure: true, changeOrigin: target.startsWith('https') } },
  },
  preview: {
    port: 4173,
    proxy: { '/api': { target, secure: true, changeOrigin: target.startsWith('https') } },
  },
})
