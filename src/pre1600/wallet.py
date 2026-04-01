"""Ed25519 wallet — key generation, signing, keystore encryption."""

import json
import os
import secrets
from dataclasses import dataclass

from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from cryptography.hazmat.primitives import hashes

from pre1600.hash import pre256_hash


@dataclass
class Wallet:
    private_key: Ed25519PrivateKey
    public_key: Ed25519PublicKey
    address: str

    @classmethod
    def create(cls) -> "Wallet":
        """Generate a fresh Ed25519 keypair and derive address."""
        private_key = Ed25519PrivateKey.generate()
        public_key = private_key.public_key()
        pub_bytes = public_key.public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw
        )
        address = pre256_hash(pub_bytes).hex()[:40]
        return cls(private_key=private_key, public_key=public_key, address=address)

    @classmethod
    def from_private_bytes(cls, raw: bytes) -> "Wallet":
        """Restore wallet from raw 32-byte private key."""
        private_key = Ed25519PrivateKey.from_private_bytes(raw)
        public_key = private_key.public_key()
        pub_bytes = public_key.public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw
        )
        address = pre256_hash(pub_bytes).hex()[:40]
        return cls(private_key=private_key, public_key=public_key, address=address)

    def get_public_bytes(self) -> bytes:
        return self.public_key.public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw
        )

    def get_private_bytes(self) -> bytes:
        return self.private_key.private_bytes(
            serialization.Encoding.Raw,
            serialization.PrivateFormat.Raw,
            serialization.NoEncryption(),
        )

    def sign(self, data: bytes) -> bytes:
        """Sign data with Ed25519 private key."""
        return self.private_key.sign(data)

    @staticmethod
    def verify(public_key_bytes: bytes, signature: bytes, data: bytes) -> bool:
        """Verify an Ed25519 signature against public key bytes."""
        try:
            pub = Ed25519PublicKey.from_public_bytes(public_key_bytes)
            pub.verify(signature, data)
            return True
        except Exception:
            return False

    @staticmethod
    def address_from_pubkey(public_key_bytes: bytes) -> str:
        """Derive address from raw public key bytes."""
        return pre256_hash(public_key_bytes).hex()[:40]

    # ── keystore (password-encrypted file) ──

    def save_keystore(self, path: str, password: str) -> None:
        """Save wallet to encrypted keystore file (PBKDF2 + AES-GCM)."""
        salt = secrets.token_bytes(16)
        kdf = PBKDF2HMAC(
            algorithm=hashes.SHA256(), length=32, salt=salt, iterations=600_000
        )
        key = kdf.derive(password.encode())
        aesgcm = AESGCM(key)
        nonce = secrets.token_bytes(12)
        priv_raw = self.get_private_bytes()
        ciphertext = aesgcm.encrypt(nonce, priv_raw, None)
        keystore = {
            "address": self.address,
            "public_key": self.get_public_bytes().hex(),
            "salt": salt.hex(),
            "nonce": nonce.hex(),
            "ciphertext": ciphertext.hex(),
        }
        with open(path, "w") as f:
            json.dump(keystore, f, indent=2)

    @classmethod
    def load_keystore(cls, path: str, password: str) -> "Wallet":
        """Load wallet from encrypted keystore file."""
        with open(path, "r") as f:
            ks = json.load(f)
        salt = bytes.fromhex(ks["salt"])
        nonce = bytes.fromhex(ks["nonce"])
        ciphertext = bytes.fromhex(ks["ciphertext"])
        kdf = PBKDF2HMAC(
            algorithm=hashes.SHA256(), length=32, salt=salt, iterations=600_000
        )
        key = kdf.derive(password.encode())
        aesgcm = AESGCM(key)
        priv_raw = aesgcm.decrypt(nonce, ciphertext, None)
        return cls.from_private_bytes(priv_raw)
