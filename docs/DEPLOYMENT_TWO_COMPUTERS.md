# Two-computer deployment

```
 COMPUTER 2 (client)                                   COMPUTER 1 (server)
 ┌──────────────────────────────┐   HTTPS (TLS 1.3)    ┌────────────────────────────────────────┐
 │ Browser → http://localhost:5173 │  port 8443 only    │ FastAPI backend  (uvicorn, TLS)        │
 │ Vite server (proxy /api) ─────┼─────────────────────▶│  - login, JWT, RBAC, RSA signatures     │
 │   trusts only certs/ca.pem    │  every request is    │  - AES-256-GCM field encryption        │
 │                               │  RSA-signed, every   │        │ Unix socket (no network)      │
 │                               │  response RSA-signed │        ▼                               │
 └──────────────────────────────┘                      │ MySQL 8  hrdb   (127.0.0.1 only)       │
                                                       └────────────────────────────────────────┘
 Firewall on computer 1: deny all incoming, allow TCP 8443 from computer 2 only (+ SSH if you use it).
```

Example addresses used below. Find your own with `ip -4 addr` (look for `inet 192.168...` on the Wi-Fi/LAN interface):

* Computer 1 (server): `192.168.0.51`
* Computer 2 (client): `192.168.0.60`

Both computers must be on the same network (same Wi-Fi/router). Check with `ping 192.168.0.51` from Computer 2.

---

## Computer 1 (server): backend + MySQL

Terminal 1:

```bash
# 1. backend + MySQL installed and configured
#    docs/BACKEND_SETUP.md steps 1-2, then docs/MYSQL_SETUP.md steps 1-3
cd ~/ACCOUNTING_SUBSYSTEM/backend

# 2. TLS certificate for this computer's LAN address (once, or when the IP changes)
bash deploy/make_certs.sh 192.168.0.51
#    -> certs/ca.pem (public, give it to computer 2), certs/ca.key (SECRET), certs/server.pem/.key

# 3. firewall (ufw)
sudo apt install -y ufw
sudo ufw default deny incoming
sudo ufw default allow outgoing
sudo ufw allow from 192.168.0.60 to any port 8443 proto tcp   # only computer 2, only the API port
# sudo ufw allow OpenSSH                                       # only if you administer it over SSH
sudo ufw enable
sudo ufw status verbose

# 4. start the backend over HTTPS, listening only on the LAN address
bash deploy/start_backend.sh 192.168.0.51
```

Leave Terminal 1 open; the backend runs there. Stop it with **Ctrl+C**.

Give `certs/ca.pem` to Computer 2 (USB stick, or `scp certs/ca.pem user@192.168.0.60:~/`).
**Never** copy `ca.key`, `server.key`, `.env` or `server_rsa_private.pem`. Those private keys stay on Computer 1.

What is deliberately *not* opened on Computer 1: MySQL port 3306 (MySQL listens on 127.0.0.1 and the
backend uses the Unix socket) and the development port 8000.

## Computer 2 (client): frontend

```bash
# 1. get the project's frontend folder onto this computer (git clone, USB or scp), then:
sudo apt install -y nodejs npm curl openssl     # Node 18+ (see docs/FRONTEND_SETUP.md)
cd ~/ACCOUNTING_SUBSYSTEM/frontend
npm ci
cp ~/ca.pem ./ca.pem                            # the CA certificate from computer 1

# 2. deployment check (network, TLS, firewall, signatures)
bash scripts/check_server.sh 192.168.0.51 ./ca.pem

# 3. start the frontend, pointing at computer 1 (NOT localhost)
BACKEND_URL=https://192.168.0.51:8443 NODE_EXTRA_CA_CERTS=$PWD/ca.pem npm run dev
```

Open **http://localhost:5173** in the browser **on Computer 2** and sign in.

Expected output of `check_server.sh`:

```
PASS  HTTPS health check with trusted CA: {"status":"ok","database":"ok"}
PASS  connection WITHOUT the project CA is refused (certificate not trusted)
PASS  plain HTTP is not served
PASS  responses carry an RSA server signature header
PASS  HSTS header present
PASS  TLS protocol TLSv1.3
PASS  MySQL port 3306 is NOT reachable from this computer
PASS  development port 8000 is not reachable
```

## Proving that the two computers really communicate (for the report)

1. On Computer 1, the backend terminal logs each request with the **client IP of Computer 2**:
   `INFO: 192.168.0.60:51234 - "POST /api/v1/employees HTTP/1.1" 201 Created`
2. Admin dashboard → Audit log: the **IP** column shows `192.168.0.60` for actions done from Computer 2.
3. On Computer 1, `sudo ss -tnp | grep 8443` shows the established connection from 192.168.0.60.
4. Optional: `sudo tcpdump -i any -A port 8443` on Computer 1 shows only encrypted TLS bytes, never JSON.
5. Run `check_server.sh` from a **third** device (or Computer 2 with the firewall rule removed for
   another IP) to see that the firewall blocks other machines.

## Shutting down safely

1. Computer 2: Sign out in the browser, then Ctrl+C in the frontend terminal.
2. Computer 1: Ctrl+C in the backend terminal (it finishes running requests first).
3. Optional on Computer 1: `bash deploy/backup_mysql.sh`, then `sudo systemctl stop mysql`.

## Notes

* **Two-factor codes depend on Computer 1's clock.** The server accepts a code for the current 30-second
  step ±1 step. Check `timedatectl` on Computer 1 shows `System clock synchronized: yes` (enable with
  `sudo timedatectl set-ntp true`); the phone with the authenticator app must use automatic time too.
  Computer 2's clock does not matter for the codes (it only signs requests, which allow ±120 s).
* If Computer 1's IP changes (DHCP), rerun `bash deploy/make_certs.sh <new-ip>` (the CA is kept, so
  Computer 2 does not need a new `ca.pem`), restart the backend and update the ufw rule. Reserving a
  fixed IP for Computer 1 in the router avoids this.
* Alternative without the Vite proxy (browser talks to the backend directly): build with
  `VITE_API_BASE=https://192.168.0.51:8443 npm run build`, set `CORS_ORIGINS=http://localhost:4173` in
  Computer 1's `.env`, and import `ca.pem` into the browser's certificate authorities. The proxy setup
  above is simpler and is the tested one.
