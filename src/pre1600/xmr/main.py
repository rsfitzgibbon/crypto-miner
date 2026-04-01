"""XMR miner entry point — connects to pool and mines Monero."""

import argparse
import asyncio
import sys
import time

from pre1600.xmr.randomx import get_flags, RANDOMX_FLAG_JIT, RANDOMX_FLAG_HARD_AES
from pre1600.xmr.stratum import StratumClient, Job
from pre1600.xmr.miner import XMRMiner

# ── known pools ──

POOLS = {
    "moneroocean": ("gulf.moneroocean.stream", 10128),
    "supportxmr": ("pool.supportxmr.com", 3333),
    "hashvault": ("pool.hashvault.pro", 3333),
    "p2pool-mini": ("p2pool-mini.com", 3333),
    "nanopool": ("xmr-eu1.nanopool.org", 14433),
}


def print_banner(workers: int, pool: str, flags: int):
    print(f"""
{'=' * 60}
  PRE-1600 XMR MINER
  Pool:     {pool}
  Workers:  {workers}
  RandomX:  JIT={'yes' if flags & RANDOMX_FLAG_JIT else 'no'}, \
HARD_AES={'yes' if flags & RANDOMX_FLAG_HARD_AES else 'no'}
{'=' * 60}
""")


async def mine_loop(
    stratum: StratumClient,
    miner: XMRMiner,
    rx_flags: int,
):
    """Main mining loop: get job -> mine -> submit -> repeat."""
    current_seed: bytes = b""
    last_job_id: str = ""
    start_time = time.time()

    # Start listening for new jobs in background
    listen_task = asyncio.create_task(stratum.listen())

    try:
        while stratum.is_connected:
            job = stratum.current_job
            if job is None:
                await asyncio.sleep(0.5)
                continue

            # Skip if same job (pool re-sent after our submit)
            if job.job_id == last_job_id:
                await asyncio.sleep(0.5)
                continue

            last_job_id = job.job_id

            # Log job
            diff = job.difficulty
            print(
                f"[JOB] id={job.job_id[:8]}... | height={job.height} | "
                f"diff={diff:,} | algo={job.algo}"
            )

            # Track seed changes
            if job.seed_hash != current_seed:
                current_seed = job.seed_hash
                print(f"[SEED] {job.seed_hash.hex()[:16]}...")

            # Mine in executor (so we don't block the event loop)
            found, nonce, result_hash, hashes = await asyncio.get_event_loop().run_in_executor(
                None,
                lambda: miner.mine_job(
                    seed_hash=job.seed_hash,
                    blob=job.blob,
                    target_int=job.target_int,
                    rx_flags=rx_flags,
                ),
            )

            if found and result_hash:
                elapsed = time.time() - start_time
                avg_rate = miner.total_hashes / max(elapsed, 0.001)
                print(
                    f"  + SHARE! nonce=0x{nonce:08x} | "
                    f"hash={result_hash.hex()[:16]}... | "
                    f"{avg_rate:.1f} H/s avg"
                )
                await stratum.submit_share(job.job_id, nonce, result_hash)

                # Wait briefly for pool response
                await asyncio.sleep(1)
                print(
                    f"  > {stratum.shares_accepted}A / "
                    f"{stratum.shares_rejected}R / "
                    f"{stratum.shares_submitted}S"
                )

    except asyncio.CancelledError:
        pass
    finally:
        listen_task.cancel()
        try:
            await listen_task
        except asyncio.CancelledError:
            pass


def main():
    parser = argparse.ArgumentParser(
        description="PRE-1600 XMR Miner — CPU Monero mining via RandomX",
    )
    parser.add_argument(
        "wallet",
        help="Your Monero (XMR) wallet address",
    )
    parser.add_argument(
        "--pool",
        default="moneroocean",
        help=f"Pool name or host:port. Names: {', '.join(POOLS.keys())} (default: moneroocean)",
    )
    parser.add_argument(
        "--workers", "-w",
        type=int,
        default=0,
        help="Number of worker processes (default: CPU count - 1)",
    )
    parser.add_argument(
        "--worker-name",
        default="pre1600",
        help="Worker/rig name shown in pool dashboard (default: pre1600)",
    )
    parser.add_argument(
        "--password",
        default="x",
        help="Pool password (default: x)",
    )

    args = parser.parse_args()

    # Resolve pool
    if ":" in args.pool:
        host, port = args.pool.rsplit(":", 1)
        pool_host, pool_port = host, int(port)
        pool_display = args.pool
    elif args.pool in POOLS:
        pool_host, pool_port = POOLS[args.pool]
        pool_display = f"{args.pool} ({pool_host}:{pool_port})"
    else:
        print(f"[ERROR] Unknown pool: {args.pool}")
        print(f"  Available: {', '.join(POOLS.keys())}")
        print(f"  Or use host:port format")
        sys.exit(1)

    rx_flags = get_flags()
    miner = XMRMiner(num_workers=args.workers)
    print_banner(miner.num_workers, pool_display, rx_flags)

    stratum = StratumClient(
        pool_host=pool_host,
        pool_port=pool_port,
        wallet_address=args.wallet,
        worker_name=args.worker_name,
        password=args.password,
    )

    start_time = time.time()

    async def run():
        if not await stratum.connect():
            print("[ERROR] Failed to connect to pool")
            sys.exit(1)

        try:
            await mine_loop(stratum, miner, rx_flags)
        except KeyboardInterrupt:
            pass
        finally:
            miner.stop()
            await stratum.disconnect()
            elapsed = time.time() - start_time
            avg = miner.total_hashes / max(elapsed, 0.001)
            print(f"\n{'=' * 60}")
            print(f"  MINING STOPPED")
            print(f"  Total hashes:    {miner.total_hashes:,}")
            print(f"  Time:            {elapsed:.0f}s")
            print(f"  Avg hashrate:    {avg:.1f} H/s")
            print(f"  Shares accepted: {stratum.shares_accepted}")
            print(f"  Shares rejected: {stratum.shares_rejected}")
            print(f"{'=' * 60}")

    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        print("\n[STOP] Interrupted")


if __name__ == "__main__":
    main()
