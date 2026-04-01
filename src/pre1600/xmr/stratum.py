"""Monero Stratum client — login, receive jobs, submit shares."""

import asyncio
import json
import time
from dataclasses import dataclass, field
from typing import Callable, Optional


@dataclass
class Job:
    """A mining job received from the pool."""
    job_id: str
    blob: bytes          # raw block template (hex-decoded)
    target: bytes        # difficulty target (hex-decoded, 4 or 8 bytes)
    seed_hash: bytes     # RandomX seed hash (32 bytes)
    height: int
    algo: str = "rx/0"
    timestamp: float = field(default_factory=time.time)

    @property
    def target_int(self) -> int:
        """Convert compact target to uint64 for hash comparison.

        Pool sends 4-byte target (LE uint32). Expand using:
            target64 = UINT64_MAX / (UINT32_MAX / target32)
        This matches xmrig's expansion formula.
        """
        raw = self.target[:4].ljust(4, b'\x00')
        t32 = int.from_bytes(raw, 'little')
        if t32 == 0:
            return 0
        return 0xFFFFFFFFFFFFFFFF // (0xFFFFFFFF // t32)

    @property
    def difficulty(self) -> int:
        """Approximate difficulty from compact target."""
        raw = self.target[:4].ljust(4, b'\x00')
        t32 = int.from_bytes(raw, 'little')
        if t32 == 0:
            return 0
        return 0xFFFFFFFF // t32


class StratumClient:
    """
    Monero Stratum protocol client.
    Connects to a pool, receives jobs, submits shares.
    """

    def __init__(
        self,
        pool_host: str,
        pool_port: int,
        wallet_address: str,
        worker_name: str = "pre1600",
        password: str = "x",
    ):
        self.pool_host = pool_host
        self.pool_port = pool_port
        self.wallet_address = wallet_address
        self.worker_name = worker_name
        self.password = password

        self._reader: Optional[asyncio.StreamReader] = None
        self._writer: Optional[asyncio.StreamWriter] = None
        self._request_id = 0
        self._login_id: str = ""
        self._connected = False

        # Callbacks
        self.on_job: Optional[Callable[[Job], None]] = None
        self.on_accepted: Optional[Callable[[], None]] = None
        self.on_rejected: Optional[Callable[[str], None]] = None

        # Current job
        self.current_job: Optional[Job] = None

        # Stats
        self.shares_submitted = 0
        self.shares_accepted = 0
        self.shares_rejected = 0

    async def connect(self) -> bool:
        """Connect to the pool and log in."""
        try:
            self._reader, self._writer = await asyncio.wait_for(
                asyncio.open_connection(self.pool_host, self.pool_port),
                timeout=15,
            )
            self._connected = True
            print(f"[STRATUM] Connected to {self.pool_host}:{self.pool_port}")
            return await self._login()
        except (ConnectionError, OSError, asyncio.TimeoutError) as e:
            print(f"[STRATUM] Connection failed: {e}")
            return False

    async def _login(self) -> bool:
        """Send login request."""
        self._request_id += 1
        login_msg = {
            "id": self._request_id,
            "jsonrpc": "2.0",
            "method": "login",
            "params": {
                "login": self.wallet_address,
                "pass": self.password,
                "rigid": self.worker_name,
                "agent": "pre1600-miner/1.0",
            },
        }
        await self._send(login_msg)
        response = await self._recv()
        if response is None:
            return False

        if "error" in response and response["error"]:
            print(f"[STRATUM] Login error: {response['error']}")
            return False

        result = response.get("result", {})
        self._login_id = result.get("id", "")
        job_data = result.get("job")
        if job_data:
            self._parse_job(job_data)
            print(f"[STRATUM] Logged in. Job received (height={self.current_job.height})")
        return True

    async def listen(self):
        """Listen for new jobs from pool (run as asyncio task)."""
        while self._connected:
            try:
                msg = await self._recv()
                if msg is None:
                    print("[STRATUM] Connection lost")
                    self._connected = False
                    break
                self._handle_message(msg)
            except (ConnectionError, asyncio.IncompleteReadError):
                print("[STRATUM] Disconnected")
                self._connected = False
                break

    def _handle_message(self, msg: dict):
        """Process incoming pool message."""
        method = msg.get("method")

        if method == "job":
            # New job from pool
            self._parse_job(msg.get("params", {}))
            if self.on_job and self.current_job:
                self.on_job(self.current_job)

        elif "id" in msg and msg["id"] is not None:
            # Response to our request (login or submit)
            error = msg.get("error")
            if error:
                self.shares_rejected += 1
                print(f"[STRATUM] Share REJECTED: {error}")
                if self.on_rejected:
                    self.on_rejected(str(error))
            else:
                result = msg.get("result", {})
                if isinstance(result, dict):
                    status = result.get("status", "")
                    if status == "OK":
                        # Could be login or submit response
                        # If it has a job key, it's login; otherwise it's a share accept
                        if "job" not in result:
                            self.shares_accepted += 1
                            print(f"[STRATUM] Share ACCEPTED!")
                            if self.on_accepted:
                                self.on_accepted()

    def _parse_job(self, data: dict):
        """Parse a job notification from the pool."""
        self.current_job = Job(
            job_id=data.get("job_id", ""),
            blob=bytes.fromhex(data.get("blob", "")),
            target=bytes.fromhex(data.get("target", "ffffffff")),
            seed_hash=bytes.fromhex(data.get("seed_hash", "0" * 64)),
            height=int(data.get("height", 0)),
            algo=data.get("algo", "rx/0"),
        )

    async def submit_share(self, job_id: str, nonce: int, result_hash: bytes) -> bool:
        """Submit a valid share to the pool."""
        self._request_id += 1
        # Nonce is 4 bytes little-endian, hex-encoded
        nonce_hex = nonce.to_bytes(4, "little").hex()
        submit_msg = {
            "id": self._request_id,
            "jsonrpc": "2.0",
            "method": "submit",
            "params": {
                "id": self._login_id,
                "job_id": job_id,
                "nonce": nonce_hex,
                "result": result_hash.hex(),
            },
        }
        self.shares_submitted += 1
        await self._send(submit_msg)
        return True

    async def _send(self, msg: dict):
        """Send a JSON-RPC message (newline-delimited)."""
        if self._writer is None:
            return
        line = json.dumps(msg) + "\n"
        self._writer.write(line.encode())
        await self._writer.drain()

    async def _recv(self) -> Optional[dict]:
        """Receive a single JSON-RPC message."""
        if self._reader is None:
            return None
        try:
            line = await asyncio.wait_for(self._reader.readline(), timeout=300)
            if not line:
                return None
            return json.loads(line.decode().strip())
        except (asyncio.TimeoutError, json.JSONDecodeError):
            return None

    async def disconnect(self):
        self._connected = False
        if self._writer:
            self._writer.close()
            try:
                await self._writer.wait_closed()
            except Exception:
                pass

    @property
    def is_connected(self) -> bool:
        return self._connected
