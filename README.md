# crypto-miner

A CPU-based Monero (XMR) miner and experimental PRE-1600 sponge-hash blockchain, built from scratch in Python with C extensions.

**Built for Ryan** — to run on an Arch Linux mining rig with [Cake Wallet](https://cakewallet.com) collecting the earnings.

## What's in here

### XMR Miner (`src/pre1600/xmr/`)

A real Monero CPU miner that connects to public pools and earns XMR to your wallet.

- **RandomX** hashing via ctypes FFI to the official C library (verified against all 5 upstream test vectors)
- **Stratum protocol** client — login, receive jobs, submit shares
- **Multiprocessing** — spawns one RandomX VM per worker process, bypasses Python GIL
- ~180 H/s on 4 workers (Intel desktop, light mode)

### PRE-1600 Blockchain (`src/pre1600/`)

A standalone proof-of-work blockchain using the PRE-1600 sponge hash (twin-prime S-box, ARX mixing, 12 rounds, 64-byte state).

- **Cython C extension** — 246x speedup over pure Python hash
- **Ed25519 wallets** with encrypted keystores (PBKDF2 + AES-GCM)
- **Signed transactions** with replay protection (per-sender nonce)
- **Binary Merkle trees** using PRE-1600 hash
- **Fee-sorted mempool** with validation and eviction
- **P2P networking** — asyncio TCP with peer discovery and gossip
- **Full CLI** — mine, wallet, send, node, validate, info

## Quick Start (Arch Linux)

```bash
# Install deps
sudo pacman -S base-devel cmake python python-pip git

# Clone
git clone https://github.com/rsfitzgibbon/crypto-miner.git
cd crypto-miner

# Build RandomX from source
git clone https://github.com/tevador/RandomX.git randomx-src
cd randomx-src && mkdir build && cd build
cmake .. -DCMAKE_BUILD_TYPE=Release
make -j$(nproc)
g++ -shared -o librandomx.so \
    -Wl,--whole-archive librandomx.a -Wl,--no-whole-archive \
    -static-libgcc -static-libstdc++ -lpthread
cp librandomx.so ../../src/pre1600/
cd ../..

# Install
pip install -e .

# Mine
xmr-mine YOUR_XMR_WALLET_ADDRESS --pool supportxmr --workers 4
```

## Pools

| Name         | Command                              | Difficulty | Notes                |
|-------------|--------------------------------------|-----------|----------------------|
| supportxmr  | `--pool supportxmr`                  | ~75K      | Best for low hashrate |
| hashvault   | `--pool hashvault`                   | varies    | Reliable             |
| p2pool-mini | `--pool p2pool-mini`                 | varies    | Decentralized        |
| moneroocean | `--pool moneroocean`                 | ~1.3M     | Too high for CPU solo |
| Custom      | `--pool your.pool.com:3333`          | varies    |                      |

## Run as a Service

```bash
sudo tee /etc/systemd/system/xmr-miner.service << 'EOF'
[Unit]
Description=XMR Miner
After=network-online.target

[Service]
Type=simple
User=miner
ExecStart=/usr/bin/python -m pre1600.xmr.main WALLET --pool supportxmr --workers 0
WorkingDirectory=/home/miner/crypto-miner
Environment=PYTHONPATH=/home/miner/crypto-miner/src
Restart=always
RestartSec=30
Nice=10

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl enable --now xmr-miner
```

## Performance Tuning

```bash
# Huge pages (recommended)
echo "vm.nr_hugepages=1280" | sudo tee /etc/sysctl.d/99-hugepages.conf
sudo sysctl -w vm.nr_hugepages=1280

# CPU performance governor
sudo pacman -S cpupower
sudo cpupower frequency-set -g performance
```

## PRE-1600 Blockchain CLI

```bash
pre1600 wallet create                          # Generate Ed25519 wallet
pre1600 mine --address ADDR --threads 4        # Mine PRE-1600 blocks
pre1600 tx --to ADDR --amount 100 --fee 1      # Send transaction
pre1600 node --port 8333                        # Run P2P node
pre1600 validate                                # Verify chain integrity
pre1600 info                                    # Chain stats
```

## Project Structure

```
src/pre1600/
    xmr/                 # Monero miner
        main.py          #   CLI + async mine loop
        stratum.py       #   Pool protocol (JSON-RPC/TCP)
        miner.py         #   Multiprocessing workers
        randomx.py       #   ctypes FFI to RandomX
    hash_c.pyx           # Cython C extension (PRE-1600)
    hash_py.py           # Pure Python fallback
    hash.py              # Auto-selects backend
    block.py             # Block + Merkle root
    chain.py             # Blockchain + difficulty retarget
    wallet.py            # Ed25519 keys + encrypted keystore
    transaction.py       # Signed TX model
    mempool.py           # Fee-sorted TX pool
    miner.py             # PRE-1600 multiprocessing miner
    cli.py               # Full CLI
    network/
        protocol.py      # Wire protocol (9 message types)
        discovery.py     # Peer gossip
        node.py          # asyncio TCP server
```

## Building RandomX on Windows

If you're on Windows instead of the mining rig:

```powershell
# Requires MSYS2 with mingw-w64-x86_64-gcc
cd randomx-src/build
cmake .. -G "MinGW Makefiles" -DCMAKE_BUILD_TYPE=Release
mingw32-make -j%NUMBER_OF_PROCESSORS%
g++ -shared -pipe -o randomx.dll -Wl,--whole-archive librandomx.a -Wl,--no-whole-archive -static-libgcc -static-libstdc++ -lpthread
copy randomx.dll ..\..\src\pre1600\
copy C:\msys64\mingw64\bin\libwinpthread-1.dll ..\..\src\pre1600\
```

## License

Do whatever you want with it.
