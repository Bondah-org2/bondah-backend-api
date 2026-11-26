#!/bin/sh
# One-time host setup: a swap file as an emergency buffer against the OOM
# killer, not extra RAM. Containers are capped by mem_limit in
# docker-compose.yml and can't swap; swap only protects the host (dockerd,
# sshd, nginx) during a spike. Safe to re-run.
#   sudo deploy/swap/setup_swap.sh            # 2G
#   sudo SWAP_SIZE=4G deploy/swap/setup_swap.sh
set -eu

SWAP_SIZE="${SWAP_SIZE:-2G}"
SWAP_FILE=/swapfile

if [ "$(id -u)" -ne 0 ]; then
    echo "Run as root (sudo)." >&2
    exit 1
fi

if swapon --show=NAME --noheadings | grep -qx "$SWAP_FILE"; then
    echo "$SWAP_FILE already active."
else
    fallocate -l "$SWAP_SIZE" "$SWAP_FILE" || dd if=/dev/zero of="$SWAP_FILE" bs=1M count="$(numfmt --from=iec "$SWAP_SIZE" | awk '{print int($1/1048576)}')"
    chmod 600 "$SWAP_FILE"
    mkswap "$SWAP_FILE"
    swapon "$SWAP_FILE"
fi

grep -q "^$SWAP_FILE " /etc/fstab || echo "$SWAP_FILE none swap sw 0 0" >> /etc/fstab

# swappiness=10: only swap under real memory pressure.
# overcommit_memory=1: Redis needs it so background saves don't fail.
cat > /etc/sysctl.d/99-bondah-memory.conf <<'EOF'
vm.swappiness=10
vm.vfs_cache_pressure=50
vm.overcommit_memory=1
EOF
sysctl --system >/dev/null

swapon --show
free -h
