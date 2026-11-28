# Frontend setup

The frontend is a React application (Vite) in `frontend/`. In the two-computer deployment it runs on
**Computer 2**. The browser on Computer 2 opens `http://localhost:5173`, and the Vite server forwards
(proxies) every `/api` call to the backend on Computer 1 over **HTTPS with certificate verification**.

## 1. Install Node.js (once)

```bash
sudo apt update
sudo apt install -y nodejs npm curl openssl
node --version      # must be 18 or newer (tested with 22)
```

If the version is older than 18, install a current one with nvm instead:
`curl -o- https://raw.githubusercontent.com/nvm-sh/nvm/v0.40.1/install.sh | bash`, open a new terminal, `nvm install 22`.

## 2. Install the frontend packages (once)

```bash
cd ~/ACCOUNTING_SUBSYSTEM/frontend
npm ci              # installs exactly the versions in package-lock.json
```

## 3. Start it

**Same computer as the backend (development):**

```bash
npm run dev         # http://localhost:5173 ; /api is proxied to http://127.0.0.1:8000
```

**Computer 2 (two-computer deployment):** copy `backend/certs/ca.pem` from Computer 1 into `frontend/`, then

```bash
cd ~/ACCOUNTING_SUBSYSTEM/frontend
BACKEND_URL=https://192.168.0.51:8443 NODE_EXTRA_CA_CERTS=$PWD/ca.pem npm run dev
```

Replace `192.168.0.51` with Computer 1's IP address. Then open **http://localhost:5173** in Firefox/Chrome on Computer 2.

* `BACKEND_URL` is the real network address of the backend. It is **not** localhost.
* `NODE_EXTRA_CA_CERTS` makes the proxy trust **only** certificates issued by the project CA. Without it,
  every API call fails with "unable to verify the first certificate". There is no silent fallback to an
  insecure connection.
* `npm run dev` listens only on `localhost` of Computer 2, so nobody else on the network can use it.
  (`npm run dev:lan` would expose it to the network; don't use it in the demo.)

Production-style build (optional): `npm run build` creates `dist/`; serve it with
`BACKEND_URL=... NODE_EXTRA_CA_CERTS=... npm run preview` (port 4173, same proxy).

## 4. Stop it

Press **Ctrl+C** in the terminal. Nothing is stored on Computer 2: session keys live only in browser memory.

## How the browser side protects requests

* At sign-in the browser creates a **non-extractable RSA-2048 key pair** (WebCrypto). Page scripts can
  use it to sign but can never read the private key. The public key is registered with the server.
* Every API request is signed: `METHOD \n path?query \n timestamp \n nonce \n SHA-256(body) \n user-id`.
* Every response is checked against the server's RSA signature (`X-Server-Signature`) before it is
  used. A response that fails is discarded with an error.
* Optional key pinning: set `VITE_SERVER_KEY_SHA256` to the SHA-256 of the server's public key PEM:
  ```bash
  curl -s --cacert ca.pem https://192.168.0.51:8443/api/v1/auth/server-key \
    | python3 -c "import sys,json,hashlib;print(hashlib.sha256(json.load(sys.stdin)['public_key_pem'].encode()).hexdigest())"
  ```

## Known limits

* Reloading the page signs you out (keys and tokens are kept in memory only, by design).
* Tested with headless Chromium only (Playwright); not tested on mobile browsers.

## Frontend tests

```bash
cd ~/ACCOUNTING_SUBSYSTEM/frontend
npm run test:e2e      # starts a throwaway backend + Vite, runs scripts/e2e.mjs and scripts/ui_test.py, cleans up
```

Needs the backend venv with Playwright (`docs/BACKEND_SETUP.md` step 2). Your real database is never touched.
