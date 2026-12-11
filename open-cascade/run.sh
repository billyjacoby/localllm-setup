#!/bin/bash
# Start open-cascade (https://github.com/egotv/open-cascade) for the LAN, inside WSL2 with networkingMode=mirrored.
#   OC_DIR=~/open-cascade NODE_IP=<this PC's LAN address> ./run.sh
# 1. The Kokoro voice (kokoro_server.py, next to this script) on 127.0.0.1:8302, when .env points TTS_BASE_URL at it.
# 2. open-cascade's ./up.sh, with LIVEKIT_CONFIG: up.sh starts `livekit-server --dev`, which listens on 127.0.0.1 only and,
#    under mirrored networking, advertises WSL's internal loopback address (10.255.255.254) for media. This makes it listen
#    on every address and advertise the PC's LAN address, so browsers on other devices can send and receive the audio.
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
OC_DIR=${OC_DIR:-$HOME/open-cascade}
NODE_IP=${NODE_IP:-$(ip -4 route get 1.1.1.1 | awk '{for (i = 1; i < NF; i++) if ($i == "src") print $(i + 1)}')}
[ -n "$NODE_IP" ] || { echo "could not find this PC's LAN address: set NODE_IP"; exit 1; }
export PATH="$HOME/.local/bin:$PATH"

if grep -q '^TTS_BASE_URL=http://127.0.0.1:8302' "$OC_DIR/.env"; then
  echo "starting kokoro ($HERE/kokoro.log)"
  (cd "$HERE" && exec uv run -q --python 3.12 --with kokoro-onnx==0.5.0 --with aiohttp python kokoro_server.py) > "$HERE/kokoro.log" 2>&1 &
  for _ in $(seq 120); do curl -sf -m 2 http://127.0.0.1:8302/health >/dev/null && break; sleep 1; done
  curl -sf -m 2 http://127.0.0.1:8302/health >/dev/null || { echo "kokoro did not start: see $HERE/kokoro.log"; exit 1; }
fi

export LIVEKIT_CONFIG="bind_addresses: [\"0.0.0.0\"]
rtc:
  node_ip: $NODE_IP
  use_external_ip: false"
echo "LiveKit: listening on 0.0.0.0, media on $NODE_IP (TCP 7881, UDP 7882)"
cd "$OC_DIR"
exec ./up.sh
