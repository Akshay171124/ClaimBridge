"""Field-level encryption and pseudonymization for PHI.

FieldCipher: AES-256-GCM with a random 96-bit nonce per value. The field
name and record key are passed as associated data, so a ciphertext copied
into a different field or a different patient's row fails to decrypt instead
of silently returning the wrong person's data. Tokens carry a key id
(v1.<kid>.<payload>) so keys can rotate: new writes use the active key, old
tokens still decrypt with their original key.

Pseudonymizer: keyed HMAC-SHA256, used to give records stable identifiers
(for audit logs and the de-identified work queue) that cannot be reversed or
recomputed without the key. A plain hash of an MRN would be guessable by
brute force over the MRN space; the key prevents that.

Keys come from the environment here. In the Azure deployment they come from
Key Vault (see ROADMAP.md).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

TOKEN_VERSION = "v1"


class DecryptionError(ValueError):
    pass


def _b64e(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _b64d(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class FieldCipher:
    def __init__(self, keys: dict[str, bytes], active_kid: str):
        if active_kid not in keys:
            raise ValueError(f"Active key id {active_kid!r} is not in the keyring")
        for kid, key in keys.items():
            if len(key) != 32:
                raise ValueError(f"Key {kid!r} must be 32 bytes for AES-256")
            if "." in kid:
                raise ValueError("Key ids must not contain '.'")
        self._keys = dict(keys)
        self._active = active_kid

    @classmethod
    def generate(cls, kid: str = "dev") -> FieldCipher:
        return cls({kid: AESGCM.generate_key(bit_length=256)}, kid)

    @classmethod
    def from_env(cls, var: str = "CLAIMBRIDGE_KEYS") -> FieldCipher:
        """Format: 'kid1:base64key,kid2:base64key'. The first key is active."""
        raw = os.environ.get(var, "")
        if not raw:
            raise KeyError(var)
        keys = {}
        for pair in raw.split(","):
            kid, _, b64 = pair.strip().partition(":")
            keys[kid] = _b64d(b64)
        return cls(keys, next(iter(keys)))

    def encrypt(self, plaintext: str, context: str) -> str:
        nonce = os.urandom(12)
        ciphertext = AESGCM(self._keys[self._active]).encrypt(nonce, plaintext.encode(), context.encode())
        return f"{TOKEN_VERSION}.{self._active}.{_b64e(nonce + ciphertext)}"

    def decrypt(self, token: str, context: str) -> str:
        try:
            version, kid, payload = token.split(".", 2)
        except ValueError as exc:
            raise DecryptionError("Malformed token") from exc
        if version != TOKEN_VERSION or kid not in self._keys:
            raise DecryptionError(f"Unknown token version or key id: {version}.{kid}")
        raw = _b64d(payload)
        try:
            return AESGCM(self._keys[kid]).decrypt(raw[:12], raw[12:], context.encode()).decode()
        except InvalidTag as exc:
            raise DecryptionError("Ciphertext was modified or used in the wrong context") from exc


class Pseudonymizer:
    def __init__(self, key: bytes):
        if len(key) < 32:
            raise ValueError("Pseudonymization key must be at least 32 bytes")
        self._key = key

    @classmethod
    def generate(cls) -> Pseudonymizer:
        return cls(secrets.token_bytes(32))

    @classmethod
    def from_env(cls, var: str = "CLAIMBRIDGE_PSEUDONYM_KEY") -> Pseudonymizer:
        raw = os.environ.get(var, "")
        if not raw:
            raise KeyError(var)
        return cls(_b64d(raw))

    def key_for(self, kind: str, value: str) -> str:
        digest = hmac.new(self._key, f"{kind}:{value}".encode(), hashlib.sha256).hexdigest()
        return f"{kind}_{digest[:20]}"
