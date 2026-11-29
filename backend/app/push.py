"""Web Push (notifications to the installed app on the phones).

How it works, in short:
- The server has one VAPID key pair. The public half goes to the phone when it
  subscribes; the private half signs every message so Google's push service
  (FCM) knows it comes from us. The pair is made once, on first use, and kept
  in backend/secrets/vapid_private.pem (outside git, readable only by the user
  running the app). Lose the file and the phones simply have to press
  "Meldingen aanzetten" again.
- Each message is encrypted for that one phone (RFC 8291, "aes128gcm"), so the
  push service can't read the text. Only the phone can.
- The message goes from the Pi straight to the push service (outbound https),
  not through Cloudflare. Cloudflare Access therefore never blocks delivery.

Packages: cryptography (encryption, key handling) and py-vapid (the VAPID
signature header). The HTTP call uses httpx, which the app already had.
"""
import base64
import json
import os
import struct
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from py_vapid import Vapid02

KEY_FILE = Path(os.environ.get("VAPID_PRIVATE_KEY_FILE")
                or Path(__file__).parent.parent / "secrets" / "vapid_private.pem")
# 'sub' tells the push service who to contact about abuse. A URL is allowed
# (RFC 8292), so no personal e-mail address ends up in every message.
VAPID_SUBJECT = os.environ.get("VAPID_SUBJECT", "https://recept.rubricmaker.party")
RECORD_SIZE = 4096
TTL_SECONDS = 6 * 3600  # a phone that is offline longer than this won't get an old reminder

_vapid: Optional[Vapid02] = None
_vapid_path: Optional[Path] = None


def b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def b64url_decode(data: str) -> bytes:
    data = data.strip()
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


def _key_file() -> Path:
    return Path(KEY_FILE)


def get_vapid() -> Vapid02:
    """Load the key pair, creating it the first time (file mode 600)."""
    global _vapid, _vapid_path
    path = _key_file()
    if _vapid is not None and _vapid_path == path:
        return _vapid
    if path.exists():
        v = Vapid02.from_file(str(path))
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(path.parent, 0o700)
        except OSError:
            pass
        v = Vapid02()
        v.generate_keys()
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(v.private_pem())
    _vapid, _vapid_path = v, path
    return v


def public_key_b64() -> str:
    """The applicationServerKey the browser needs to subscribe."""
    raw = get_vapid().public_key.public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return b64url_encode(raw)


def encrypt(payload: bytes, p256dh: str, auth: str, salt: Optional[bytes] = None,
            server_private: Optional[ec.EllipticCurvePrivateKey] = None) -> bytes:
    """Encrypt one message for one subscription (RFC 8291 + RFC 8188 aes128gcm).
    salt/server_private are only passed in by tests."""
    ua_public = b64url_decode(p256dh)
    auth_secret = b64url_decode(auth)
    if len(ua_public) != 65 or len(auth_secret) < 16:
        raise ValueError("Ongeldige sleutels van het apparaat")
    server_private = server_private or ec.generate_private_key(ec.SECP256R1())
    as_public = server_private.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    ua_key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_public)
    shared = server_private.exchange(ec.ECDH(), ua_key)

    ikm = HKDF(hashes.SHA256(), 32, salt=auth_secret,
               info=b"WebPush: info\x00" + ua_public + as_public).derive(shared)
    salt = salt or os.urandom(16)
    cek = HKDF(hashes.SHA256(), 16, salt=salt, info=b"Content-Encoding: aes128gcm\x00").derive(ikm)
    nonce = HKDF(hashes.SHA256(), 12, salt=salt, info=b"Content-Encoding: nonce\x00").derive(ikm)
    if len(payload) > RECORD_SIZE - 17 - 86:
        raise ValueError("Bericht te lang voor één pushmelding")
    ciphertext = AESGCM(cek).encrypt(nonce, payload + b"\x02", None)
    header = salt + struct.pack("!I", RECORD_SIZE) + bytes([len(as_public)]) + as_public
    return header + ciphertext


class SendResult:
    def __init__(self, ok: bool, gone: bool = False, status: Optional[int] = None, error: str = ""):
        self.ok, self.gone, self.status, self.error = ok, gone, status, error


def send(endpoint: str, p256dh: str, auth: str, data: dict, urgency: str = "high") -> SendResult:
    """Send one message. gone=True means the subscription is dead (phone
    unsubscribed or app removed) and should be deleted."""
    try:
        body = encrypt(json.dumps(data, ensure_ascii=False).encode(), p256dh, auth)
    except ValueError as e:
        return SendResult(False, gone=True, error=str(e))
    parts = urlsplit(endpoint)
    if parts.scheme != "https" or not parts.netloc:
        return SendResult(False, gone=True, error="Ongeldig adres")
    headers = get_vapid().sign({"aud": f"{parts.scheme}://{parts.netloc}", "sub": VAPID_SUBJECT})
    headers.update({
        "Content-Encoding": "aes128gcm",
        "Content-Type": "application/octet-stream",
        "TTL": str(TTL_SECONDS),
        "Urgency": urgency,
    })
    try:
        resp = httpx.post(endpoint, content=body, headers=headers, timeout=15)
    except httpx.HTTPError as e:
        return SendResult(False, error=f"Netwerkfout: {e.__class__.__name__}")
    if resp.status_code in (200, 201, 202):
        return SendResult(True, status=resp.status_code)
    # 404/410: subscription expired or removed. Other errors (for example 403
    # after the keys were recreated) are counted by the caller, which removes
    # a subscription after several failures in a row.
    gone = resp.status_code in (404, 410)
    return SendResult(False, gone=gone, status=resp.status_code, error=resp.text[:200])
