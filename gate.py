#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LumenDraft access gate — AES-256-GCM password verifier and session tokens.

- Password verification: PBKDF2-HMAC-SHA256 derives a 256-bit key from the
  candidate password and stored salt; AES-256-GCM decrypts a stored verifier.
  The plaintext password is never stored on disk.
- Session cookie: JSON payload is encrypted with AES-256-GCM using an
  ephemeral per-process 256-bit key (restart invalidates sessions).
"""
import base64
import json
import os
import secrets
import time

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

PBKDF2_ITERATIONS = 210_000
MAGIC = b"LumenDraft:access:v1"
AAD_VERIFIER = b"lumendraft-access-verifier-v1"
AAD_SESSION = b"lumendraft-session-v1"
DEFAULT_PASSWORD = "lumendraft"
SESSION_COOKIE = "ld_session"
DEFAULT_SESSION_HOURS = 12.0


def _b64e(b):
    return base64.urlsafe_b64encode(b).decode("ascii").rstrip("=")


def _b64d(s):
    s = str(s)
    return base64.urlsafe_b64decode((s + "=" * (-len(s) % 4)).encode("ascii"))


def derive_key(password, salt, iterations=PBKDF2_ITERATIONS):
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=int(iterations))
    return kdf.derive(str(password).encode("utf-8"))


def make_cipher(password):
    """Return an opaque ACCESS_PASSWORD_CIPHER value (AES-256-GCM verifier)."""
    salt = secrets.token_bytes(16)
    nonce = secrets.token_bytes(12)
    key = derive_key(password, salt, PBKDF2_ITERATIONS)
    ct = AESGCM(key).encrypt(nonce, MAGIC, AAD_VERIFIER)
    return "v1$%d$%s$%s$%s" % (PBKDF2_ITERATIONS, _b64e(salt), _b64e(nonce), _b64e(ct))


class Gate:
    def __init__(self, password=None, cipher=None, session_hours=None):
        cipher = (cipher or "").strip()
        self.using_default = False
        if cipher:
            parts = cipher.split("$")
            if len(parts) != 5 or parts[0] != "v1":
                raise ValueError("ACCESS_PASSWORD_CIPHER 格式无效")
            self.iterations = int(parts[1])
            self.salt = _b64d(parts[2])
            self.nonce = _b64d(parts[3])
            self.ct = _b64d(parts[4])
        else:
            password = password if password else ""
            if not password:
                password = DEFAULT_PASSWORD
                self.using_default = True
            self.iterations = PBKDF2_ITERATIONS
            self.salt = secrets.token_bytes(16)
            self.nonce = secrets.token_bytes(12)
            key = derive_key(password, self.salt, self.iterations)
            self.ct = AESGCM(key).encrypt(self.nonce, MAGIC, AAD_VERIFIER)
        try:
            hours = float(os.environ.get("ACCESS_SESSION_HOURS", "") or (session_hours if session_hours is not None else DEFAULT_SESSION_HOURS))
        except Exception:
            hours = DEFAULT_SESSION_HOURS
        hours = max(0.05, min(24.0 * 30, hours))
        self.session_seconds = int(hours * 3600)
        self._session_key = secrets.token_bytes(32)

    def verify(self, password):
        if not isinstance(password, str) or not password or len(password) > 1024:
            return False
        try:
            key = derive_key(password, self.salt, self.iterations)
            return AESGCM(key).decrypt(self.nonce, self.ct, AAD_VERIFIER) == MAGIC
        except Exception:
            return False

    def issue_session(self):
        now = int(time.time())
        payload = json.dumps({
            "exp": now + self.session_seconds,
            "iat": now,
            "jti": secrets.token_hex(8),
        }, separators=(",", ":")).encode("utf-8")
        nonce = secrets.token_bytes(12)
        ct = AESGCM(self._session_key).encrypt(nonce, payload, AAD_SESSION)
        return _b64e(nonce + ct)

    def check_session(self, token):
        if not token or not isinstance(token, str) or len(token) > 2048:
            return False
        try:
            raw = _b64d(token)
            if len(raw) < 13:
                return False
            nonce, ct = raw[:12], raw[12:]
            payload = json.loads(AESGCM(self._session_key).decrypt(nonce, ct, AAD_SESSION))
            return int(payload.get("exp", 0)) > int(time.time())
        except Exception:
            return False


if __name__ == "__main__":
    import argparse
    import getpass

    ap = argparse.ArgumentParser(description="LumenDraft access password helper (AES-256-GCM + PBKDF2)")
    ap.add_argument("--encrypt", nargs="?", const="__PROMPT__", metavar="PASSWORD",
                    help="生成 ACCESS_PASSWORD_CIPHER（不写参数则交互式输入，避免明文进入 shell 历史）")
    args = ap.parse_args()
    if args.encrypt:
        pw = getpass.getpass("访问密码: ") if args.encrypt == "__PROMPT__" else args.encrypt
        if not pw:
            raise SystemExit("密码不能为空")
        print("ACCESS_PASSWORD_CIPHER=" + make_cipher(pw))
    else:
        ap.print_help()
