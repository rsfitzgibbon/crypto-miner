"""CLI entry point — python -m pre1600 or `pre1600` command."""

import argparse
import asyncio
import getpass
import sys
import time

from pre1600.block import Block
from pre1600.chain import Blockchain
from pre1600.hash import BACKEND
from pre1600.mempool import Mempool
from pre1600.miner import Miner
from pre1600.transaction import Transaction
from pre1600.wallet import Wallet


def print_banner():
    print(r"""
  ██████╗██╗   ██╗██████╗ ███████╗██████╗ ██████╗ ██████╗ ██╗   ██╗██████╗ ████████╗
 ██╔════╝╚██╗ ██╔╝██╔══██╗██╔════╝██╔══██╗██╔══██╗██╔══██╗██║   ██║██╔══██╗╚══██╔══╝
 ██║      ╚████╔╝ ██████╔╝█████╗  ██████╔╝██████╔╝██║  ██║██║   ██║██████╔╝   ██║
 ██║       ╚██╔╝  ██╔══██╗██╔══╝  ██╔══██╗██╔══██╗██║  ██║██║   ██║██╔══██╗   ██║
 ╚██████╗   ██║   ██████╔╝███████╗██║  ██║██████╔╝██████╔╝╚██████╔╝██║  ██║   ██║
  ╚═════╝   ╚═╝   ╚═════╝ ╚══════╝╚═╝  ╚═╝╚═════╝ ╚═════╝  ╚═════╝ ╚═╝  ╚═╝   ╚═╝
                    Powered by PRE-1600 Sponge Hash
                    rsfitzgibbon/pre-1600
    """)
    print(f"  Hash backend: {BACKEND}\n")


# ── commands ──


def cmd_mine(args):
    address = args.address or "miner_1"
    workers = args.workers or 0
    blocks = args.blocks or 0
    chain_file = args.chain or "blockchain.json"

    bc = Blockchain(chain_file)
    miner = Miner(bc, address, workers)

    try:
        miner.mine(max_blocks=blocks)
    except KeyboardInterrupt:
        print("\n[STOP] Mining interrupted by user")
        miner.stop()
    finally:
        print(f"[CHAIN] {len(bc.chain)} blocks | Valid: {bc.validate()}")


def cmd_validate(args):
    chain_file = args.chain or "blockchain.json"
    bc = Blockchain(chain_file)
    if bc.validate():
        print(f"[OK] Chain valid: {len(bc.chain)} blocks")
    else:
        print(f"[FAIL] Chain invalid!")
        sys.exit(1)


def cmd_info(args):
    chain_file = args.chain or "blockchain.json"
    bc = Blockchain(chain_file)
    print(f"\nBlockchain Info ({chain_file}):")
    print(f"  Blocks:      {len(bc.chain)}")
    print(f"  Difficulty:  {bc.difficulty}")
    if bc.chain:
        latest = bc.get_latest()
        print(f"  Latest:      #{latest.index} | {latest.hash[:32]}...")
        print(f"  Genesis:     {bc.chain[0].hash[:32]}...")
    print()


def cmd_wallet(args):
    if args.wallet_cmd == "create":
        w = Wallet.create()
        print(f"\n  New Wallet Created")
        print(f"  Address:    {w.address}")
        print(f"  Public key: {w.get_public_bytes().hex()}")

        if args.keystore:
            password = getpass.getpass("  Encryption password: ")
            if not password:
                print("  [WARN] Empty password — keystore will be weakly protected")
            w.save_keystore(args.keystore, password)
            print(f"  Saved to:   {args.keystore}")
        else:
            # Print private key (user should save it)
            print(f"  Private key: {w.get_private_bytes().hex()}")
            print(f"  [WARN] Save your private key! It won't be shown again.")
        print()

    elif args.wallet_cmd == "balance":
        chain_file = args.chain or "blockchain.json"
        bc = Blockchain(chain_file)
        balance = bc.get_balance(args.address)
        print(f"\n  Balance for {args.address}: {balance} coins\n")

    elif args.wallet_cmd == "import":
        if args.keystore:
            password = getpass.getpass("  Decryption password: ")
            w = Wallet.load_keystore(args.keystore, password)
        elif args.private_key:
            w = Wallet.from_private_bytes(bytes.fromhex(args.private_key))
        else:
            print("[ERROR] Provide --keystore or --private-key")
            sys.exit(1)
        print(f"\n  Imported Wallet")
        print(f"  Address: {w.address}\n")


def cmd_tx(args):
    chain_file = args.chain or "blockchain.json"
    bc = Blockchain(chain_file)

    # Load sender wallet
    if args.keystore:
        password = getpass.getpass("Wallet password: ")
        wallet = Wallet.load_keystore(args.keystore, password)
    elif args.private_key:
        wallet = Wallet.from_private_bytes(bytes.fromhex(args.private_key))
    else:
        print("[ERROR] Provide --keystore or --private-key to sign the transaction")
        sys.exit(1)

    # Determine sender nonce (count of previous TXs from this address)
    sender_nonce = 0
    for block in bc.chain:
        for tx in block.transactions:
            if isinstance(tx, dict) and tx.get("from") == wallet.address:
                sender_nonce += 1
            elif hasattr(tx, "sender") and tx.sender == wallet.address:
                sender_nonce += 1

    tx = Transaction.create_signed(
        wallet=wallet,
        recipient=args.to,
        amount=int(args.amount),
        fee=int(args.fee or 0),
        nonce=sender_nonce,
        timestamp=time.time(),
    )
    print(f"[TX] {wallet.address[:16]}... -> {args.to[:16]}... | {args.amount} coins | fee={args.fee or 0}")
    print(f"     TX hash: {tx.tx_hash()}")
    print(f"     Sig valid: {tx.verify()}")

    # Add to pending (as dict for backwards compat with chain storage)
    bc.add_transaction(tx.to_dict())
    bc.save()
    print(f"     Added to pending transactions\n")


def cmd_node(args):
    chain_file = args.chain or "blockchain.json"
    bc = Blockchain(chain_file)
    mempool = Mempool()
    seeds = []
    if args.seeds:
        for s in args.seeds.split(","):
            parts = s.strip().split(":")
            if len(parts) == 2:
                seeds.append((parts[0], int(parts[1])))

    from pre1600.network.node import Node

    node = Node(bc, mempool, host="0.0.0.0", port=args.port or 8333, seeds=seeds)

    async def run():
        await node.start()
        print(f"[NODE] Running on port {args.port or 8333}. Press Ctrl+C to stop.")
        try:
            await asyncio.Event().wait()  # run forever
        except asyncio.CancelledError:
            pass
        finally:
            await node.stop()

    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        print("\n[NODE] Shutting down")


def cmd_pool(args):
    """Pool simulation (kept from original for testing)."""
    import struct as st
    from pre1600.hash import pre256_hash

    chain_file = args.chain or "blockchain.json"
    bc = Blockchain(chain_file)

    print(f"\n[POOL] Starting pool simulation...")
    num_workers = int(args.workers or 3)
    num_shares = int(args.shares or 20)
    simulated_miners = [f"worker_{i}" for i in range(num_workers)]
    share_difficulty = max(1, bc.difficulty - 2)

    print(f"  Workers: {num_workers} | Target shares: {num_shares} | Share difficulty: {share_difficulty}")

    miners: dict[str, float] = {}
    total_shares = 0
    shares_found = 0
    nonce = 0

    while shares_found < num_shares and nonce < 10_000_000:
        miner_addr = simulated_miners[shares_found % num_workers]
        h = pre256_hash(st.pack("<I", nonce)).hex()
        target = "0" * share_difficulty
        if h.startswith(target):
            miners[miner_addr] = miners.get(miner_addr, 0) + 1
            total_shares += 1
            shares_found += 1
        nonce += 1

    print(f"\n[POOL] Share statistics:")
    print(f"  Total shares: {total_shares}")
    for addr, shares in sorted(miners.items()):
        pct = shares / max(total_shares, 1) * 100
        print(f"    {addr}: {shares:.0f} shares ({pct:.1f}%)")

    reward = 50 >> (len(bc.chain) // 210000)
    if reward < 1:
        reward = 1
    print(f"\n[POOL] Payouts ({reward} coins):")
    for addr, shares in sorted(miners.items()):
        payout = (shares / max(total_shares, 1)) * reward
        print(f"    {addr}: {payout:.4f} coins")
    print()


# ── main ──


def main():
    print_banner()

    parser = argparse.ArgumentParser(
        description="PRE-1600 Blockchain — Proof-of-Work Mining System",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    subparsers = parser.add_subparsers(dest="command", help="Command to run")

    # mine
    p_mine = subparsers.add_parser("mine", help="Start mining blocks")
    p_mine.add_argument("--address", "-a", help="Miner wallet address")
    p_mine.add_argument("--workers", "-w", type=int, help="Number of worker processes (default: CPU count - 1)")
    p_mine.add_argument("--blocks", "-b", type=int, default=0, help="Blocks to mine (0=forever)")
    p_mine.add_argument("--chain", "-c", help="Blockchain file path")

    # validate
    p_val = subparsers.add_parser("validate", help="Validate the blockchain")
    p_val.add_argument("--chain", "-c", help="Blockchain file path")

    # info
    p_info = subparsers.add_parser("info", help="Show blockchain info")
    p_info.add_argument("--chain", "-c", help="Blockchain file path")

    # wallet
    p_wallet = subparsers.add_parser("wallet", help="Wallet management")
    wallet_sub = p_wallet.add_subparsers(dest="wallet_cmd")

    pw_create = wallet_sub.add_parser("create", help="Create a new wallet")
    pw_create.add_argument("--keystore", "-k", help="Save encrypted keystore to file")

    pw_balance = wallet_sub.add_parser("balance", help="Check wallet balance")
    pw_balance.add_argument("address", help="Wallet address")
    pw_balance.add_argument("--chain", "-c", help="Blockchain file path")

    pw_import = wallet_sub.add_parser("import", help="Import a wallet")
    pw_import.add_argument("--keystore", "-k", help="Encrypted keystore file")
    pw_import.add_argument("--private-key", help="Raw hex private key")

    # tx
    p_tx = subparsers.add_parser("tx", help="Send a signed transaction")
    p_tx.add_argument("--to", required=True, help="Recipient address")
    p_tx.add_argument("--amount", required=True, help="Amount to send")
    p_tx.add_argument("--fee", default="0", help="Miner fee")
    p_tx.add_argument("--keystore", "-k", help="Sender keystore file")
    p_tx.add_argument("--private-key", help="Sender raw hex private key")
    p_tx.add_argument("--chain", "-c", help="Blockchain file path")

    # node
    p_node = subparsers.add_parser("node", help="Run P2P node")
    p_node.add_argument("--port", "-p", type=int, default=8333, help="Listen port")
    p_node.add_argument("--seeds", "-s", help="Comma-separated seed peers (host:port,...)")
    p_node.add_argument("--chain", "-c", help="Blockchain file path")

    # pool
    p_pool = subparsers.add_parser("pool", help="Run pool simulation")
    p_pool.add_argument("--workers", "-w", type=int, help="Number of simulated workers")
    p_pool.add_argument("--shares", "-s", type=int, help="Number of shares to simulate")
    p_pool.add_argument("--chain", "-c", help="Blockchain file path")

    args = parser.parse_args()
    if not args.command:
        parser.print_help()
        sys.exit(0)

    handlers = {
        "mine": cmd_mine,
        "validate": cmd_validate,
        "info": cmd_info,
        "wallet": cmd_wallet,
        "tx": cmd_tx,
        "node": cmd_node,
        "pool": cmd_pool,
    }
    handler = handlers.get(args.command)
    if handler:
        handler(args)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
