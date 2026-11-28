#!/usr/bin/env bash
# Creates the TLS material for the two-computer deployment (run on COMPUTER 1, from backend/):
#     bash deploy/make_certs.sh 192.168.0.51            # the server's LAN IP (add more IPs/names if needed)
# Output in backend/certs/ (never commit it; *.pem and certs/ are git-ignored):
#   ca.pem / ca.key       - a private Certificate Authority for this project (keep ca.key secret)
#   server.pem/server.key - the HTTPS certificate of the backend, valid for the names/IPs given
# Copy ONLY certs/ca.pem to computer 2 (it is public). It lets computer 2 verify the server.
set -euo pipefail
[ $# -ge 1 ] || { echo "usage: $0 <server-ip-or-hostname> [more ...]"; exit 1; }
cd "$(dirname "$0")/.."
mkdir -p certs && chmod 700 certs && cd certs
SAN="DNS:localhost,IP:127.0.0.1"
for n in "$@"; do
  if [[ $n =~ ^[0-9.]+$ ]]; then SAN="$SAN,IP:$n"; else SAN="$SAN,DNS:$n"; fi
done
if [ ! -f ca.key ]; then
  openssl req -x509 -newkey rsa:3072 -sha256 -days 825 -nodes -keyout ca.key -out ca.pem \
    -subj "/CN=UniHR Project CA" -addext "basicConstraints=critical,CA:TRUE" \
    -addext "keyUsage=critical,keyCertSign,cRLSign" 2>/dev/null
  echo "created CA certs/ca.pem"
fi
openssl req -newkey rsa:3072 -sha256 -nodes -keyout server.key -out server.csr -subj "/CN=$1" 2>/dev/null
openssl x509 -req -in server.csr -CA ca.pem -CAkey ca.key -CAcreateserial -days 397 -sha256 -out server.pem \
  -extfile <(printf "subjectAltName=%s\nextendedKeyUsage=serverAuth\nkeyUsage=critical,digitalSignature,keyEncipherment\nbasicConstraints=CA:FALSE\n" "$SAN") 2>/dev/null
rm -f server.csr
chmod 600 ca.key server.key
echo "created server certificate for: $SAN"
openssl x509 -in server.pem -noout -subject -enddate
