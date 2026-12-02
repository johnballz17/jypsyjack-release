#!/usr/bin/env bash
# ============================================================
#   Jypsy Jack's Shack v7 - Linux / Ubuntu Server Runner
# ============================================================

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

PORT="${PORT:-3000}"

echo "============================================================"
echo "  JYPSY JACK'S SHACK v7 // LINUX UBUNTU WEB SERVER"
echo "============================================================"
echo "  Serving Directory : $SCRIPT_DIR"
echo "  Listening Port    : $PORT"
echo "  Local URL         : http://localhost:$PORT/index.html"
echo "  Private Login     : http://localhost:$PORT/login.html"
echo "============================================================"

# Ensure python3 is installed
if ! command -v python3 &>/dev/null; then
    echo "[ERROR] Python 3 is not installed!"
    echo "Install with: sudo apt-get update && sudo apt-get install -y python3"
    exit 1
fi

# Optional: free port 3000 if already occupied
if command -v lsof &>/dev/null; then
    OLD_PID=$(lsof -ti :$PORT || true)
    if [ -n "$OLD_PID" ]; then
        echo "[*] Releasing port $PORT from process $OLD_PID..."
        kill -9 $OLD_PID 2>/dev/null || true
        sleep 1
    fi
fi

exec python3 launcher.py --server --port "$PORT"
