"""ComRad crypto: byte-compatible with the phone app's src/net/e2e.ts.

Tested both ways against the phone on 2026-12-16 (handoff section 6):
  login email  = callsign.lower() with '/' -> '.s.' + '@callsign.atlas-phone.app'
  login secret = base64(PBKDF2-SHA256(password, 'atlas-login:' + CALLSIGN, 100k, 32))
  account key  = ECDH P-256; key_box = salt16 | iv12 | AES-256-GCM(PKCS#8)
                 with AES key PBKDF2-SHA256(password, salt16, 310k, 32)
  locked file  = 'ATX1' | ephemeral pub (65) | iv (12) | AES-256-GCM(wav)+tag,
                 file key HKDF-SHA256(ECDH x, salt=eph pub, info='atlas transmission')
Needs the 'cryptography' package (apt python3-cryptography).
"""
import base64
import os

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from cryptography.exceptions import InvalidTag  # noqa: F401  (callers catch it)

MAGIC = b'ATX1'
LOGIN_ITER = 100_000
BOX_ITER = 310_000
LOGIN_DOMAIN = 'callsign.atlas-phone.app'


def b64(b):
    return base64.b64encode(b).decode('ascii')


def unb64(s):
    return base64.b64decode(s)


def _pbkdf2(password, salt, iters):
    return PBKDF2HMAC(hashes.SHA256(), 32, salt, iters).derive(password.encode('utf-8'))


def login_email(callsign):
    return callsign.lower().replace('/', '.s.') + '@' + LOGIN_DOMAIN


def login_secret(callsign, password):
    """What PocketBase gets as the 'password' (never the real password)."""
    return b64(_pbkdf2(password, ('atlas-login:' + callsign.upper()).encode('utf-8'), LOGIN_ITER))


def _pkcs8(priv):
    return priv.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8,
                              serialization.NoEncryption())


def _box(pkcs8, password):
    salt, iv = os.urandom(16), os.urandom(12)
    ct = AESGCM(_pbkdf2(password, salt, BOX_ITER)).encrypt(iv, pkcs8, None)
    return b64(salt + iv + ct)


def make_keys(password):
    """SIGN UP: returns (public_key_b64, key_box_b64, private_key)."""
    priv = ec.generate_private_key(ec.SECP256R1())
    pub = priv.public_key().public_bytes(serialization.Encoding.X962,
                                         serialization.PublicFormat.UncompressedPoint)
    return b64(pub), _box(_pkcs8(priv), password), priv


def open_key_box(key_box, password):
    """LOGIN on any device: the private key back from the server's key_box.
    Raises InvalidTag on a wrong password."""
    u = unb64(key_box)
    salt, iv, ct = u[:16], u[16:28], u[28:]
    pkcs8 = AESGCM(_pbkdf2(password, salt, BOX_ITER)).decrypt(iv, ct, None)
    return serialization.load_der_private_key(pkcs8, None)


def relock(priv, new_password):
    """CHANGE PASSWORD: the same private key in a new key_box."""
    return _box(_pkcs8(priv), new_password)


def private_to_der(priv):
    return _pkcs8(priv)


def private_from_der(der):
    return serialization.load_der_private_key(der, None)


def _file_key(priv, pub, eph_raw):
    shared = priv.exchange(ec.ECDH(), pub)  # 32-byte x coordinate (= WebCrypto deriveBits 256)
    return HKDF(hashes.SHA256(), 32, eph_raw, b'atlas transmission').derive(shared)


def lock(wav_bytes, their_public_key_b64):
    """Lock one WAV for one comrade."""
    theirs = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), unb64(their_public_key_b64))
    eph = ec.generate_private_key(ec.SECP256R1())
    eph_raw = eph.public_key().public_bytes(serialization.Encoding.X962,
                                            serialization.PublicFormat.UncompressedPoint)
    iv = os.urandom(12)
    return MAGIC + eph_raw + iv + AESGCM(_file_key(eph, theirs, eph_raw)).encrypt(iv, wav_bytes, None)


# ── group transmissions (handoff 4d): one sealed copy, its key locked per member ──
GMAGIC = b'ATG1'


def seal(wav_bytes, key):
    iv = os.urandom(12)
    return GMAGIC + iv + AESGCM(key).encrypt(iv, wav_bytes, None)


def unseal(blob, key):
    if len(blob) < 4 + 12 + 16 or blob[:4] != GMAGIC:
        raise ValueError('NOT A LOCKED GROUP TRANSMISSION')
    return AESGCM(key).decrypt(blob[4:16], blob[16:], None)


def unlock(blob, my_private_key):
    if len(blob) < 4 + 65 + 12 + 16 or blob[:4] != MAGIC:
        raise ValueError('NOT A LOCKED TRANSMISSION')
    eph_raw, iv, ct = blob[4:69], blob[69:81], blob[81:]
    eph = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), eph_raw)
    return AESGCM(_file_key(my_private_key, eph, eph_raw)).decrypt(iv, ct, None)
