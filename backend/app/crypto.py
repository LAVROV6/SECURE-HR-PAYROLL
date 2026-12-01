"""Symmetric field encryption (AES-256-GCM), keyed blind index, RSA signatures and RSA-OAEP encryption."""
import base64
import hashlib
import hmac
import os

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .config import settings

VERSION = b"\x01"


def _derive(purpose: str) -> bytes:
    return hmac.new(settings.master_key, purpose.encode(), hashlib.sha256).digest()


def encrypt(text: str, purpose: str) -> bytes:
    nonce = os.urandom(12)
    ct = AESGCM(_derive("enc:" + purpose)).encrypt(nonce, text.encode(), purpose.encode())
    return VERSION + nonce + ct


def decrypt(blob: bytes, purpose: str) -> str:
    if blob[:1] != VERSION:
        raise ValueError("unknown ciphertext version")
    nonce, ct = blob[1:13], blob[13:]
    return AESGCM(_derive("enc:" + purpose)).decrypt(nonce, ct, purpose.encode()).decode()


def blind_index(value: str, purpose: str = "blind") -> str:
    return hmac.new(_derive("idx:" + purpose), value.encode(), hashlib.sha256).hexdigest()


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ---- RSA (RSASSA-PKCS1-v1_5 with SHA-256) ----
_server_key = None


def server_private_key():
    global _server_key
    if _server_key is None:
        path = settings.server_key_path
        if os.path.exists(path):
            with open(path, "rb") as f:
                _server_key = serialization.load_pem_private_key(f.read(), password=None)
        else:
            _server_key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
            pem = _server_key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(pem)
    return _server_key


def server_public_pem() -> str:
    return server_private_key().public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    ).decode()


def sign(message: bytes) -> str:
    sig = server_private_key().sign(message, padding.PKCS1v15(), hashes.SHA256())
    return base64.b64encode(sig).decode()


def load_public_key(pem: str):
    key = serialization.load_pem_public_key(pem.encode())
    if not isinstance(key, rsa.RSAPublicKey) or key.key_size < 2048:
        raise ValueError("RSA public key of at least 2048 bits required")
    return key


def verify(public_pem: str, message: bytes, sig_b64: str) -> bool:
    try:
        key = load_public_key(public_pem)
        key.verify(base64.b64decode(sig_b64), message, padding.PKCS1v15(), hashes.SHA256())
        return True
    except (InvalidSignature, ValueError):
        return False
    except Exception:
        return False


# ---- RSA-OAEP (MGF1 + SHA-256): delivers an admin-assigned temporary password to the requester ----
# The server only ever holds the requester's PUBLIC key; the private key stays on the requester's device.
_OAEP = padding.OAEP(mgf=padding.MGF1(algorithm=hashes.SHA256()), algorithm=hashes.SHA256(), label=None)


def key_fingerprint(public_pem: str) -> str:
    """SHA-256 of the DER (SubjectPublicKeyInfo) encoding; read aloud to the admin to prove key ownership."""
    der = load_public_key(public_pem).public_bytes(serialization.Encoding.DER,
                                                   serialization.PublicFormat.SubjectPublicKeyInfo)
    return hashlib.sha256(der).hexdigest()


def rsa_encrypt(public_pem: str, plaintext: str) -> bytes:
    return load_public_key(public_pem).encrypt(plaintext.encode(), _OAEP)


def rsa_decrypt(private_key, ciphertext: bytes) -> str:
    """Receiving side only (the browser does the same with WebCrypto); the server never calls this."""
    return private_key.decrypt(ciphertext, _OAEP).decode()
