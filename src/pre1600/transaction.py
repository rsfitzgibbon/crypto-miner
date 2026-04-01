"""Signed transaction model."""

import json
import struct
from dataclasses import dataclass

from pre1600.hash import pre256_hash
from pre1600.wallet import Wallet


@dataclass
class Transaction:
    sender: str        # address (hex, 40 chars) or "coinbase"
    recipient: str     # address (hex, 40 chars)
    amount: int        # smallest unit (no floats)
    fee: int           # miner fee
    nonce: int         # per-sender sequential nonce (replay protection)
    timestamp: float
    public_key: bytes  # sender's Ed25519 public key (32 bytes)
    signature: bytes   # Ed25519 signature (64 bytes)

    def signing_payload(self) -> bytes:
        """Data that gets signed: sender|recipient|amount|fee|nonce|timestamp."""
        return (
            self.sender.encode()
            + self.recipient.encode()
            + struct.pack("<Q Q Q d", self.amount, self.fee, self.nonce, self.timestamp)
        )

    def tx_hash(self) -> str:
        """Transaction ID = PRE-1600 hash of the serialized TX."""
        return pre256_hash(self.serialize()).hex()

    def serialize(self) -> bytes:
        """Canonical byte serialization for hashing/Merkle."""
        return json.dumps(self.to_dict(), sort_keys=True).encode()

    def verify(self) -> bool:
        """Verify signature and address derivation."""
        if self.sender == "coinbase":
            return True
        # Check address matches public key
        if Wallet.address_from_pubkey(self.public_key) != self.sender:
            return False
        return Wallet.verify(self.public_key, self.signature, self.signing_payload())

    def to_dict(self) -> dict:
        return {
            "sender": self.sender,
            "recipient": self.recipient,
            "amount": self.amount,
            "fee": self.fee,
            "nonce": self.nonce,
            "timestamp": self.timestamp,
            "public_key": self.public_key.hex() if self.public_key else "",
            "signature": self.signature.hex() if self.signature else "",
            "type": "coinbase" if self.sender == "coinbase" else "transfer",
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Transaction":
        return cls(
            sender=d["sender"],
            recipient=d["recipient"],
            amount=int(d["amount"]),
            fee=int(d.get("fee", 0)),
            nonce=int(d.get("nonce", 0)),
            timestamp=float(d.get("timestamp", 0)),
            public_key=bytes.fromhex(d["public_key"]) if d.get("public_key") else b"",
            signature=bytes.fromhex(d["signature"]) if d.get("signature") else b"",
        )

    @classmethod
    def create_signed(
        cls,
        wallet: "Wallet",
        recipient: str,
        amount: int,
        fee: int,
        nonce: int,
        timestamp: float,
    ) -> "Transaction":
        """Create and sign a transaction with the given wallet."""
        tx = cls(
            sender=wallet.address,
            recipient=recipient,
            amount=amount,
            fee=fee,
            nonce=nonce,
            timestamp=timestamp,
            public_key=wallet.get_public_bytes(),
            signature=b"",
        )
        tx.signature = wallet.sign(tx.signing_payload())
        return tx

    @classmethod
    def create_coinbase(cls, recipient: str, amount: int, block_index: int) -> "Transaction":
        """Create a coinbase (mining reward) transaction."""
        return cls(
            sender="coinbase",
            recipient=recipient,
            amount=amount,
            fee=0,
            nonce=block_index,
            timestamp=0.0,
            public_key=b"",
            signature=b"",
        )
