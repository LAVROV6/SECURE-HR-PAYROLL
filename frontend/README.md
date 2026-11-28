# Frontend (React + Vite)

Three dashboards (Administrator, HR Officer, Finance Officer), chosen by the role returned at login.
All API calls go through `src/lib/api.js`. It signs every request with a per-session, non-extractable
RSA key (WebCrypto) and discards any response whose server signature does not verify.

```bash
npm ci
npm run dev                  # http://localhost:5173, /api proxied to http://127.0.0.1:8000
# Computer 2 of the two-computer deployment:
BACKEND_URL=https://<computer-1-ip>:8443 NODE_EXTRA_CA_CERTS=$PWD/ca.pem npm run dev
npm run test:e2e             # throwaway backend + signing e2e + Chromium UI test
bash scripts/check_server.sh <computer-1-ip> ca.pem
```

Full instructions: [../docs/FRONTEND_SETUP.md](../docs/FRONTEND_SETUP.md).

| Path | Purpose |
|---|---|
| `src/lib/signing.js` | WebCrypto key generation, request signing, response verification |
| `src/lib/api.js` | API client: login flow, signed requests, token refresh, readable errors |
| `src/pages/` | `Login`, `Admin`, `HR`, `Finance` dashboards |
| `src/components/ui.jsx` | tables with loading state, notices, two-click confirm button, validation helpers |
| `scripts/e2e.mjs` | runs the browser signing code in Node against a live backend (10 checks) |
| `scripts/ui_test.py` | drives the real UI in headless Chromium through all roles (15 checks) |
| `scripts/run_e2e.sh` | runs both on a throwaway stack |
| `scripts/check_server.sh` | deployment/TLS/firewall check from computer 2 |
