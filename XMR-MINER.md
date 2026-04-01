# PRE-1600 XMR Miner — Current Findings & Arch Linux Install Guide

## Overview

CPU-based Monero (XMR) miner written in Python. Uses the official RandomX algorithm via ctypes FFI bindings to the compiled RandomX C library. Connects to real Monero mining pools via the Stratum protocol and mines to your wallet.

## Current Findings (2026-04-01)

### What Works

- **RandomX hashing is verified correct** — passes all 5 official test vectors from the RandomX test suite (interpreter + JIT modes)
- **Stratum protocol** — connects to MoneroOcean, SupportXMR, HashVault, P2Pool-mini, Nanopool
- **Pool login and job reception** — successfully receives mining jobs with seed hash, blob, target, difficulty
- **Multiprocessing** — spawns N worker processes (default: CPU cores - 1), each with its own RandomX VM
- **Hash rate** — ~45 H/s per worker, ~181 H/s total on 4 workers (Intel desktop CPU, light mode)
- **Nonce management** — randomized base, strided per worker, no duplicates across jobs
- **Target expansion** — matches xmrig formula: `target64 = UINT64_MAX / (UINT32_MAX / target32)`

### Known Issues

- **Share acceptance pending** — one share found on SupportXMR was rejected due to a now-fixed bug (was submitting RandomX V2 commitment hash instead of raw hash). After the fix, no share has been found yet in subsequent runs (statistically normal — expected ~7 min per share at diff=75,000 and 181 H/s, high variance)
- **MoneroOcean difficulty too high** — assigns diff=1,280,169+ which means ~2 hours per share at our hashrate. Use SupportXMR instead (diff=75,000)
- **Light mode only** — uses ~256 MB cache per VM (not 2 GB full dataset). ~4x slower than full mode but much less RAM

### Architecture

```
src/pre1600/xmr/
  main.py       — CLI entry point, pool selection, async mine loop
  stratum.py    — Monero Stratum client (JSON-RPC over TCP)
  miner.py      — Multiprocessing worker manager
  randomx.py    — ctypes FFI wrapper for RandomX DLL/SO

src/pre1600/
  randomx.dll        — Compiled RandomX library (Windows)
  libwinpthread-1.dll — Required pthread dependency (Windows)
```

### Performance

| Workers | Hash Rate | RAM Usage | Expected Share Time (diff=75K) |
|---------|-----------|-----------|-------------------------------|
| 1       | ~45 H/s   | ~300 MB   | ~28 min                       |
| 2       | ~90 H/s   | ~550 MB   | ~14 min                       |
| 4       | ~181 H/s  | ~1.1 GB   | ~7 min                        |
| 8       | ~360 H/s  | ~2.1 GB   | ~3.5 min                      |

Light mode (cache only). Full dataset mode would be ~4x faster but uses ~2 GB per VM.

---

## Installation on Arch Linux

### Prerequisites

```bash
# Update system
sudo pacman -Syu

# Install build tools and Python
sudo pacman -S base-devel cmake python python-pip git

# Install Python cryptography library (needed for PRE-1600 wallets, optional for XMR-only)
pip install cryptography>=43.0
```

### Step 1: Clone and Build RandomX

```bash
# Clone the project
git clone <your-repo-url> ~/crypto-miner
cd ~/crypto-miner

# Clone RandomX source
git clone https://github.com/tevador/RandomX.git randomx-src

# Build RandomX shared library
cd randomx-src
mkdir build && cd build
cmake .. -DCMAKE_BUILD_TYPE=Release
make -j$(nproc)

# The library is at: randomx-src/build/librandomx.a
# Create shared library
cd ~/crypto-miner/randomx-src/build
g++ -shared -o librandomx.so -Wl,--whole-archive librandomx.a -Wl,--no-whole-archive -static-libgcc -static-libstdc++ -lpthread

# Copy to the package directory
cp librandomx.so ~/crypto-miner/src/pre1600/librandomx.so
```

### Step 2: Install the Python Package

```bash
cd ~/crypto-miner

# Install in development mode
pip install -e .

# Or install normally
pip install .
```

### Step 3: Verify RandomX Works

```bash
cd ~/crypto-miner
python -c "
import sys; sys.path.insert(0, 'src')
from pre1600.xmr.randomx import RandomXVM, get_flags
flags = get_flags()
print(f'RandomX flags: {flags}')
print(f'  JIT:      {bool(flags & 8)}')
print(f'  HARD_AES: {bool(flags & 2)}')
vm = RandomXVM(b'test key 000', flags)
h = vm.hash(b'This is a test')
expected = '639183aae1bf4c9a35884cb46b09cad9175f04efd7684e7262a0ac1c2f0b4e3f'
print(f'Hash test: {\"PASS\" if h.hex() == expected else \"FAIL\"}')
vm.close()
"
```

You should see `Hash test: PASS`.

### Step 4: Start Mining

```bash
# Basic usage (SupportXMR, recommended for low hashrate)
xmr-mine YOUR_XMR_WALLET_ADDRESS --pool supportxmr

# With custom worker count
xmr-mine YOUR_XMR_WALLET_ADDRESS --pool supportxmr --workers 4

# With custom worker name (shows in pool dashboard)
xmr-mine YOUR_XMR_WALLET_ADDRESS --pool supportxmr --worker-name myrig

# Custom pool (host:port)
xmr-mine YOUR_XMR_WALLET_ADDRESS --pool pool.example.com:3333

# Or run as module
python -m pre1600.xmr.main YOUR_XMR_WALLET_ADDRESS --pool supportxmr
```

### Available Pools

| Pool Name    | Host:Port                      | Notes                    |
|-------------|-------------------------------|--------------------------|
| moneroocean | gulf.moneroocean.stream:10128 | High difficulty, not ideal for low hashrate |
| supportxmr  | pool.supportxmr.com:3333      | Good starting difficulty (~75K) |
| hashvault   | pool.hashvault.pro:3333       | Popular, reliable        |
| p2pool-mini | p2pool-mini.com:3333          | Decentralized pool       |
| nanopool    | xmr-eu1.nanopool.org:14433    | EU server                |

### Step 5: Run as a Service (systemd)

Create a systemd unit for persistent mining:

```bash
sudo tee /etc/systemd/system/xmr-miner.service << 'EOF'
[Unit]
Description=PRE-1600 XMR Miner
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=miner
Group=miner
ExecStart=/usr/bin/python -m pre1600.xmr.main YOUR_XMR_WALLET_ADDRESS --pool supportxmr --workers 0
WorkingDirectory=/home/miner/crypto-miner
Environment=PYTHONPATH=/home/miner/crypto-miner/src
Restart=always
RestartSec=30
Nice=10

# Memory limits (adjust per your RAM)
MemoryMax=4G

# Security hardening
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=read-only
ReadWritePaths=/home/miner/crypto-miner

[Install]
WantedBy=multi-user.target
EOF
```

```bash
# Create miner user
sudo useradd -r -m -s /bin/bash miner
sudo cp -r ~/crypto-miner /home/miner/
sudo chown -R miner:miner /home/miner/crypto-miner

# Enable and start
sudo systemctl daemon-reload
sudo systemctl enable xmr-miner
sudo systemctl start xmr-miner

# Check status
sudo systemctl status xmr-miner
sudo journalctl -u xmr-miner -f
```

### Step 6: Huge Pages (Optional, Recommended)

RandomX benefits significantly from huge pages. On Arch Linux:

```bash
# Enable huge pages (1280 pages = ~2.5 GB, enough for 8 VMs in light mode)
sudo sysctl -w vm.nr_hugepages=1280

# Make permanent
echo "vm.nr_hugepages=1280" | sudo tee -a /etc/sysctl.d/99-hugepages.conf

# Verify
cat /proc/meminfo | grep HugePages
```

To use huge pages in the miner, the RandomX `RANDOMX_FLAG_LARGE_PAGES` flag (1) needs to be OR'd into the flags. The `get_flags()` function auto-detects this on systems with huge pages available.

### Step 7: Monitor

```bash
# Watch live output
sudo journalctl -u xmr-miner -f

# Check pool dashboard
# SupportXMR: https://supportxmr.com — search your wallet address
# MoneroOcean: https://moneroocean.stream — search your wallet address
```

---

## Mining Rig Optimization Tips

### CPU Governor

```bash
# Install cpupower
sudo pacman -S cpupower

# Set performance governor
sudo cpupower frequency-set -g performance

# Make persistent
sudo systemctl enable cpupower
echo "governor='performance'" | sudo tee /etc/default/cpupower
```

### NUMA Awareness

For multi-socket systems, pin workers to specific NUMA nodes:

```bash
# Check topology
lscpu | grep NUMA
numactl --hardware

# Run miner pinned to NUMA node 0
numactl --cpunodebind=0 --membind=0 xmr-mine WALLET --pool supportxmr --workers 4
```

### Disable Unnecessary Services

```bash
# Minimal Arch install for mining rig
sudo systemctl disable bluetooth
sudo systemctl disable cups
sudo systemctl disable avahi-daemon
# Keep: NetworkManager, sshd, xmr-miner
```

### Full Dataset Mode (2 GB RAM per VM)

For rigs with plenty of RAM, full dataset mode is ~4x faster. Edit `randomx.py` and add `RANDOMX_FLAG_FULL_MEM` (4) to the flags in `RandomXVM.__init__`. Requires ~2 GB per worker instead of ~256 MB.

---

## File Reference

| File | Purpose |
|------|---------|
| `src/pre1600/xmr/main.py` | CLI entry point, pool config, async mine loop |
| `src/pre1600/xmr/stratum.py` | Monero Stratum protocol (login, job, submit) |
| `src/pre1600/xmr/miner.py` | Multiprocessing worker manager |
| `src/pre1600/xmr/randomx.py` | ctypes FFI bindings to RandomX library |
| `src/pre1600/randomx.dll` | Compiled RandomX (Windows) |
| `src/pre1600/librandomx.so` | Compiled RandomX (Linux — you build this) |
| `pyproject.toml` | Package config, entry points: `pre1600`, `xmr-mine` |
| `randomx-src/` | RandomX C source (cloned from tevador/RandomX) |

## Wallet Setup

Install [Cake Wallet](https://cakewallet.com) (desktop or mobile) or any Monero wallet. Your wallet address is the `wallet` argument to `xmr-mine`. Pool payouts happen automatically when your balance reaches the pool's minimum threshold (typically 0.003-0.1 XMR depending on pool).
