"""P2P protocol — message types and serialization (JSON over TCP with length prefix)."""

import json
import struct
from enum import Enum
from typing import Any


class MsgType(str, Enum):
    VERSION = "version"
    GETBLOCKS = "getblocks"
    BLOCKS = "blocks"
    TX = "tx"
    BLOCK = "block"
    GETPEERS = "getpeers"
    PEERS = "peers"
    PING = "ping"
    PONG = "pong"


PROTOCOL_VERSION = 1
MAGIC = b"PRE1"  # 4-byte magic for framing


def encode_message(msg_type: MsgType, payload: dict[str, Any]) -> bytes:
    """Encode a message: MAGIC(4) + LENGTH(4) + JSON body."""
    body = json.dumps({"type": msg_type.value, **payload}).encode()
    return MAGIC + struct.pack("<I", len(body)) + body


def decode_message(data: bytes) -> tuple[MsgType, dict[str, Any]] | None:
    """Decode a single message from raw bytes. Returns (type, payload) or None."""
    try:
        obj = json.loads(data)
        msg_type = MsgType(obj.pop("type"))
        return msg_type, obj
    except (json.JSONDecodeError, ValueError, KeyError):
        return None


def make_version(height: int, port: int) -> bytes:
    return encode_message(MsgType.VERSION, {"version": PROTOCOL_VERSION, "height": height, "port": port})


def make_getblocks(start_index: int, count: int = 50) -> bytes:
    return encode_message(MsgType.GETBLOCKS, {"start": start_index, "count": count})


def make_blocks(blocks: list[dict]) -> bytes:
    return encode_message(MsgType.BLOCKS, {"blocks": blocks})


def make_tx(tx_dict: dict) -> bytes:
    return encode_message(MsgType.TX, {"tx": tx_dict})


def make_block(block_dict: dict) -> bytes:
    return encode_message(MsgType.BLOCK, {"block": block_dict})


def make_getpeers() -> bytes:
    return encode_message(MsgType.GETPEERS, {})


def make_peers(peer_list: list[tuple[str, int]]) -> bytes:
    return encode_message(MsgType.PEERS, {"peers": [{"host": h, "port": p} for h, p in peer_list]})


def make_ping() -> bytes:
    return encode_message(MsgType.PING, {})


def make_pong() -> bytes:
    return encode_message(MsgType.PONG, {})
