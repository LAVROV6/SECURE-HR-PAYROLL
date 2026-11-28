#!/usr/bin/env bash
# Deployment check, run on COMPUTER 2:   bash scripts/check_server.sh <computer-1-ip> [ca.pem]
# Verifies: network reachability, HTTPS with a trusted certificate, no plaintext HTTP,
# untrusted clients refused, MySQL port not exposed, response signature header present.
set -u
IP=${1:?usage: $0 <server-ip> [path/to/ca.pem]}
CA=${2:-./ca.pem}
PORT=${PORT:-8443}
pass=0; fail=0
ok()  { echo "PASS  $*"; pass=$((pass+1)); }
bad() { echo "FAIL  $*"; fail=$((fail+1)); }

[ -f "$CA" ] || { echo "CA file $CA not found (copy backend/certs/ca.pem from computer 1)"; exit 1; }
ping -c 1 -W 2 "$IP" >/dev/null 2>&1 && ok "ping $IP" || echo "INFO  ping blocked or failed (not required)"
out=$(curl -s -m 5 --cacert "$CA" "https://$IP:$PORT/api/v1/health") && [[ $out == *'"database":"ok"'* ]] \
  && ok "HTTPS health check with trusted CA: $out" || bad "HTTPS health check failed: ${out:-no answer} (backend running? firewall? IP in certificate?)"
curl -s -m 5 "https://$IP:$PORT/api/v1/health" >/dev/null 2>&1; [ $? -eq 60 ] \
  && ok "connection WITHOUT the project CA is refused (certificate not trusted)" || bad "server certificate accepted without the project CA"
curl -s -m 5 "http://$IP:$PORT/api/v1/health" >/dev/null 2>&1 && bad "plain HTTP answered" || ok "plain HTTP is not served"
h=$(curl -sI -m 5 --cacert "$CA" "https://$IP:$PORT/api/v1/health" | tr -d '\r')
grep -qi '^x-server-signature:' <<<"$h" && ok "responses carry an RSA server signature header" || bad "no X-Server-Signature header"
grep -qi '^strict-transport-security:' <<<"$h" && ok "HSTS header present" || bad "no HSTS header"
proto=$(echo | openssl s_client -connect "$IP:$PORT" -CAfile "$CA" 2>/dev/null | grep -m1 -oE 'TLSv1\.[0-9]')
[[ $proto == TLSv1.3 || $proto == TLSv1.2 ]] && ok "TLS protocol $proto" || bad "TLS protocol: ${proto:-unknown}"
if timeout 3 bash -c "</dev/tcp/$IP/3306" 2>/dev/null; then bad "MySQL port 3306 is reachable from this computer"; else ok "MySQL port 3306 is NOT reachable from this computer"; fi
if timeout 3 bash -c "</dev/tcp/$IP/8000" 2>/dev/null; then bad "development port 8000 is reachable"; else ok "development port 8000 is not reachable"; fi
echo; echo "$pass passed, $fail failed"; [ $fail -eq 0 ]
