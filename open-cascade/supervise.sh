#!/bin/bash
# Run open-cascade only while the gateway says the PC is free: stop it when game mode starts (a game or a Moonlight stream),
# start it again when game mode ends. Calls need Qwen4, which the gateway unloads for games, and the speech-to-text and voice servers use CPU and RAM a game may want.
#   GATEWAY=http://127.0.0.1:8080 RUN=<folder of this script>/run.sh ./supervise.sh
GATEWAY=${GATEWAY:-http://127.0.0.1:8080}
RUN=${RUN:-$(cd "$(dirname "$0")" && pwd)/run.sh}
pid=
log() { echo "$(date '+%F %T') $*"; }
running() { [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; }
# up.sh started without a terminal cannot stop its children, so each run gets its own process group and stop() ends all of it
stop() { [ -n "$pid" ] && { kill -TERM -- "-$pid" 2>/dev/null; wait "$pid" 2>/dev/null; sleep 2; kill -KILL -- "-$pid" 2>/dev/null; }; pid=; }
trap 'stop; exit 0' INT TERM HUP
while :; do
  gaming=$(curl -s -m 3 "$GATEWAY/health" | python3 -c 'import json, sys; print(json.load(sys.stdin).get("gaming"))' 2>/dev/null)
  if [ "$gaming" = True ]; then
    running && { log "game mode: stopping open-cascade"; stop; }
  elif [ "$gaming" = False ] && ! running; then
    [ -n "$pid" ] && { log "open-cascade stopped by itself: restarting in 30 s (see ~/open-cascade/logs/)"; stop; sleep 30; }
    log "starting open-cascade"; setsid "$RUN" & pid=$!
  fi
  sleep 5
done
