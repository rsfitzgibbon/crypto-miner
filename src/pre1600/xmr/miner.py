"""XMR multiprocessing miner — spawns workers with RandomX VMs."""

import multiprocessing
import random
import struct
import time
from multiprocessing import Process, Value, Queue
from ctypes import c_bool, c_uint32


def _worker(
    worker_id: int,
    seed_hash: bytes,
    blob: bytes,
    target_int: int,
    nonce_start: int,
    nonce_stride: int,
    found_event_flag,   # multiprocessing.Value(c_bool)
    winning_nonce,      # multiprocessing.Value(c_uint32)
    result_hash_queue: Queue,
    hash_count_queue: Queue,
    stop_flag,          # multiprocessing.Value(c_bool)
    rx_flags: int,
):
    """
    Worker process: create its own RandomX VM, search nonces.
    The blob has a 4-byte nonce field at offset 39 (Monero convention).
    """
    from pre1600.xmr.randomx import RandomXVM

    try:
        vm = RandomXVM(seed_hash, rx_flags)
    except RuntimeError as e:
        print(f"  [Worker {worker_id}] Failed to create VM: {e}")
        return

    nonce = nonce_start
    local_hashes = 0
    report_interval = 50
    blob_buf = bytearray(blob)

    try:
        while not stop_flag.value and not found_event_flag.value:
            # Inject nonce at offset 39 (standard Monero nonce position)
            struct.pack_into("<I", blob_buf, 39, nonce & 0xFFFFFFFF)

            h = vm.hash(bytes(blob_buf))
            local_hashes += 1

            # Compare last 8 bytes of hash (LE uint64) against target
            hash_val = int.from_bytes(h[24:32], "little")
            if hash_val < target_int:
                found_event_flag.value = True
                winning_nonce.value = nonce & 0xFFFFFFFF
                result_hash_queue.put(h)
                hash_count_queue.put(local_hashes)
                return

            nonce += nonce_stride
            if nonce > 0xFFFFFFFF:
                nonce = worker_id

            if local_hashes % report_interval == 0:
                hash_count_queue.put(local_hashes)
                local_hashes = 0

    finally:
        if local_hashes > 0:
            hash_count_queue.put(local_hashes)
        vm.close()


class XMRMiner:
    """Manages worker processes for XMR mining."""

    def __init__(self, num_workers: int = 0):
        self.num_workers = num_workers or max(1, multiprocessing.cpu_count() - 1)
        self.total_hashes = 0
        self.running = False
        self._processes: list[Process] = []
        self._stop_flag = Value(c_bool, False)
        # Global nonce base — randomized, incremented after each job
        self._nonce_base = random.randint(0, 0x7FFFFFFF)

    def mine_job(
        self,
        seed_hash: bytes,
        blob: bytes,
        target_int: int,
        rx_flags: int,
    ) -> tuple[bool, int, bytes, int]:
        """
        Mine a single job until a valid nonce is found or stopped.
        Returns (found, nonce, result_hash, hashes_computed).
        """
        found_flag = Value(c_bool, False)
        winning_nonce = Value(c_uint32, 0)
        result_queue: Queue = Queue()
        hash_queue: Queue = Queue()
        self._stop_flag.value = False

        # Each job starts from a unique nonce range to avoid duplicates
        base = self._nonce_base
        self._nonce_base = (self._nonce_base + self.num_workers * 100000) & 0xFFFFFFFF

        self._processes = []
        for i in range(self.num_workers):
            nonce_start = (base + i) & 0xFFFFFFFF
            p = Process(
                target=_worker,
                args=(
                    i,
                    seed_hash,
                    blob,
                    target_int,
                    nonce_start,
                    self.num_workers,
                    found_flag,
                    winning_nonce,
                    result_queue,
                    hash_queue,
                    self._stop_flag,
                    rx_flags,
                ),
                daemon=True,
            )
            p.start()
            self._processes.append(p)

        # Monitor
        job_hashes = 0
        start = time.time()
        while not found_flag.value and not self._stop_flag.value:
            while not hash_queue.empty():
                try:
                    job_hashes += hash_queue.get_nowait()
                except Exception:
                    break
            elapsed = time.time() - start
            rate = job_hashes / max(elapsed, 0.001)
            print(
                f"  # {job_hashes:>8,} H | {rate:>6.1f} H/s | {elapsed:>5.0f}s",
                end="\r",
                flush=True,
            )
            time.sleep(0.5)

        # Collect remaining
        for p in self._processes:
            p.join(timeout=5)
        while not hash_queue.empty():
            try:
                job_hashes += hash_queue.get_nowait()
            except Exception:
                break

        self.total_hashes += job_hashes
        print()  # newline after \r

        result_hash = b""
        if not result_queue.empty():
            try:
                result_hash = result_queue.get_nowait()
            except Exception:
                pass

        return found_flag.value, winning_nonce.value, result_hash, job_hashes

    def stop(self):
        """Signal all workers to stop."""
        self._stop_flag.value = True
        for p in self._processes:
            p.join(timeout=3)
            if p.is_alive():
                p.terminate()
