"""P2P node — asyncio TCP server + client for block/TX relay and chain sync."""

import asyncio
import struct
import json
import time
from typing import Optional

from pre1600.block import Block
from pre1600.chain import Blockchain
from pre1600.mempool import Mempool
from pre1600.transaction import Transaction
from pre1600.network.protocol import (
    MAGIC,
    MsgType,
    decode_message,
    make_version,
    make_getblocks,
    make_blocks,
    make_tx,
    make_block,
    make_getpeers,
    make_peers,
    make_pong,
)
from pre1600.network.discovery import PeerManager


class Node:
    def __init__(
        self,
        blockchain: Blockchain,
        mempool: Mempool,
        host: str = "0.0.0.0",
        port: int = 8333,
        seeds: list[tuple[str, int]] | None = None,
    ):
        self.blockchain = blockchain
        self.mempool = mempool
        self.host = host
        self.port = port
        self.peers = PeerManager(seeds)
        self._connections: dict[tuple[str, int], asyncio.StreamWriter] = {}
        self._server: Optional[asyncio.Server] = None

    async def start(self):
        """Start the TCP server and connect to seeds."""
        self._server = await asyncio.start_server(
            self._handle_connection, self.host, self.port
        )
        addr = self._server.sockets[0].getsockname()
        print(f"[NODE] Listening on {addr[0]}:{addr[1]}")

        # Connect to seed peers
        for host, port in self.peers.get_peers():
            asyncio.create_task(self._connect_to_peer(host, port))

        # Periodic peer gossip
        asyncio.create_task(self._gossip_loop())

    async def stop(self):
        if self._server:
            self._server.close()
            await self._server.wait_closed()
        for writer in self._connections.values():
            writer.close()
        self._connections.clear()

    # ── incoming connections ──

    async def _handle_connection(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ):
        peer_addr = writer.get_extra_info("peername")
        peer_key = (peer_addr[0], peer_addr[1]) if peer_addr else ("unknown", 0)
        self._connections[peer_key] = writer
        self.peers.add_peer(*peer_key)
        print(f"[NODE] Incoming connection from {peer_key[0]}:{peer_key[1]}")

        # Send our version
        height = len(self.blockchain.chain)
        writer.write(make_version(height, self.port))
        await writer.drain()

        try:
            await self._read_loop(reader, writer, peer_key)
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            self._connections.pop(peer_key, None)
            writer.close()

    async def _connect_to_peer(self, host: str, port: int):
        """Outbound connection to a peer."""
        peer_key = (host, port)
        if peer_key in self._connections:
            return
        try:
            reader, writer = await asyncio.open_connection(host, port)
            self._connections[peer_key] = writer
            self.peers.add_peer(host, port)
            print(f"[NODE] Connected to {host}:{port}")

            # Send version
            height = len(self.blockchain.chain)
            writer.write(make_version(height, self.port))
            await writer.drain()

            await self._read_loop(reader, writer, peer_key)
        except (ConnectionError, OSError) as e:
            print(f"[NODE] Failed to connect to {host}:{port}: {e}")
            self.peers.remove_peer(host, port)
        finally:
            self._connections.pop(peer_key, None)

    # ── message reading ──

    async def _read_loop(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        peer_key: tuple[str, int],
    ):
        """Read framed messages: MAGIC(4) + LEN(4) + JSON body."""
        while True:
            # Read magic
            magic = await reader.readexactly(4)
            if magic != MAGIC:
                continue
            # Read length
            length_bytes = await reader.readexactly(4)
            length = struct.unpack("<I", length_bytes)[0]
            if length > 10_000_000:  # 10MB sanity limit
                continue
            body = await reader.readexactly(length)
            result = decode_message(body)
            if result is None:
                continue
            msg_type, payload = result
            self.peers.add_peer(*peer_key)  # refresh last_seen
            await self._handle_message(msg_type, payload, writer, peer_key)

    # ── message handlers ──

    async def _handle_message(
        self,
        msg_type: MsgType,
        payload: dict,
        writer: asyncio.StreamWriter,
        peer_key: tuple[str, int],
    ):
        if msg_type == MsgType.VERSION:
            peer_height = payload.get("height", 0)
            our_height = len(self.blockchain.chain)
            if peer_height > our_height:
                # Request missing blocks
                writer.write(make_getblocks(our_height))
                await writer.drain()

        elif msg_type == MsgType.GETBLOCKS:
            start = payload.get("start", 0)
            count = min(payload.get("count", 50), 50)
            blocks = self.blockchain.chain[start : start + count]
            writer.write(make_blocks([b.to_dict() for b in blocks]))
            await writer.drain()

        elif msg_type == MsgType.BLOCKS:
            blocks_data = payload.get("blocks", [])
            added = 0
            for bd in blocks_data:
                block = Block.from_dict(bd)
                if block.index == len(self.blockchain.chain):
                    if self._validate_incoming_block(block):
                        self.blockchain.accept_block(block)
                        added += 1
            if added > 0:
                print(f"[SYNC] Added {added} blocks from {peer_key[0]}:{peer_key[1]}")
                # Request more if there might be more
                if len(blocks_data) >= 50:
                    writer.write(make_getblocks(len(self.blockchain.chain)))
                    await writer.drain()

        elif msg_type == MsgType.TX:
            tx_data = payload.get("tx", {})
            tx = Transaction.from_dict(tx_data)
            ok, reason = self.mempool.add(tx)
            if ok:
                # Relay to other peers
                await self._broadcast_except(make_tx(tx_data), peer_key)

        elif msg_type == MsgType.BLOCK:
            block_data = payload.get("block", {})
            block = Block.from_dict(block_data)
            if block.index == len(self.blockchain.chain):
                if self._validate_incoming_block(block):
                    self.blockchain.accept_block(block)
                    print(
                        f"[NODE] Accepted block #{block.index} from "
                        f"{peer_key[0]}:{peer_key[1]}"
                    )
                    # Remove mined TXs from mempool
                    for tx in block.transactions:
                        if isinstance(tx, dict):
                            tx_obj = Transaction.from_dict(tx)
                            self.mempool.remove(tx_obj.tx_hash())
                    # Relay
                    await self._broadcast_except(make_block(block_data), peer_key)

        elif msg_type == MsgType.GETPEERS:
            peers = self.peers.get_active_peers()
            writer.write(make_peers(peers))
            await writer.drain()

        elif msg_type == MsgType.PEERS:
            for p in payload.get("peers", []):
                host = p.get("host", "")
                port = p.get("port", 0)
                if host and port and (host, port) not in self._connections:
                    self.peers.add_peer(host, port)
                    asyncio.create_task(self._connect_to_peer(host, port))

        elif msg_type == MsgType.PING:
            writer.write(make_pong())
            await writer.drain()

    def _validate_incoming_block(self, block: Block) -> bool:
        """Basic validation for an incoming block."""
        target = "0" * block.difficulty
        if not block.hash.startswith(target):
            return False
        if block.compute_hash() != block.hash:
            return False
        if self.blockchain.chain:
            if block.prev_hash != self.blockchain.chain[-1].hash:
                return False
        return True

    # ── broadcasting ──

    async def _broadcast_except(self, data: bytes, exclude: tuple[str, int]):
        """Send data to all connected peers except the source."""
        for key, writer in list(self._connections.items()):
            if key == exclude:
                continue
            try:
                writer.write(data)
                await writer.drain()
            except (ConnectionError, OSError):
                self._connections.pop(key, None)

    async def broadcast_block(self, block: Block):
        """Broadcast a newly mined block to all peers."""
        data = make_block(block.to_dict())
        for key, writer in list(self._connections.items()):
            try:
                writer.write(data)
                await writer.drain()
            except (ConnectionError, OSError):
                self._connections.pop(key, None)

    async def broadcast_tx(self, tx: Transaction):
        """Broadcast a new transaction to all peers."""
        data = make_tx(tx.to_dict())
        for key, writer in list(self._connections.items()):
            try:
                writer.write(data)
                await writer.drain()
            except (ConnectionError, OSError):
                self._connections.pop(key, None)

    # ── maintenance ──

    async def _gossip_loop(self):
        """Periodically request peers from connections."""
        while True:
            await asyncio.sleep(60)
            for key, writer in list(self._connections.items()):
                try:
                    writer.write(make_getpeers())
                    await writer.drain()
                except (ConnectionError, OSError):
                    self._connections.pop(key, None)
