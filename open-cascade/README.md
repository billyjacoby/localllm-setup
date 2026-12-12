# Voice calls: open-cascade on the gateway

[open-cascade](https://github.com/egotv/open-cascade) is an open-source phone-call-style voice agent: a web page, a
LiveKit room, speech to text, a chat model and a voice. Its own model (a Gemma 4 31B fine-tune) does not fit a 16 GB
card next to anything else, so here it talks to the gateway's Qwen4 instead. It runs in WSL2 on the same PC.

| part | what runs | where |
|---|---|---|
| page, room server (LiveKit), agent | open-cascade, unchanged | WSL2 |
| speech to text | NVIDIA Parakeet TDT 0.6B v3 (open-cascade's local speech server) | CPU |
| replies | `qwen4-35b-a3b` through the gateway, thinking off | GPU (the gateway's Basalt engine) |
| voice | Kokoro-82M (`kokoro_server.py` here), voice `af_heart` | CPU |

Measured (2026-12-11, RTX 5080 16 GB, Ryzen 5 5600X, 32 GB RAM, scripted call with `call_test.py`): **reply gap median
1.94 s** from the end of the caller's line to the agent's first audio. That is end-of-turn detection ~0.85 s (VAD 0.55 s
of quiet + the turn detector), speech to text ~0.25 s, Qwen4's first token ~0.55 s and Kokoro's first audio ~0.4 s.
open-cascade's own numbers: 1.83 s on an A100, 2.02 s on a Mac Studio; GPT-Live 1.79 s.

## Why these choices

- **Not their model.** The smallest GGUF of `Gemma-4-31B-Persona-Voice` is 16.7 GB (IQ4_XS): more than the whole card.
  Partly on the CPU it would be ~10 tokens/s, too slow for a call. Qwen4 answers a short turn in ~0.5 s. Their speaking
  style prompt (`SPEECH_SECTION=1`: short turns, fillers, false starts) works with any model.
- **Not their voices.** Breeze TTS 2 (the default) needs up to ~8 GB of VRAM; Basalt keeps the card nearly full
  (~13 GB of experts and cache), so they do not fit together. It is also research and non-commercial only. The Qwen3-TTS
  preset voices (`aiden`, ...) ran slower than real time here: 4.3 s to make 1.8 s of audio, with no streaming, and
  "Ha, fair." once came out as 14.5 s of audio. Kokoro on the CPU makes 3.9 s of audio in 0.9 s and uses no VRAM.
- **Game mode.** `supervise.sh` stops the whole stack when the gateway reports a game or a Moonlight stream and starts it
  again afterwards (Qwen4 is unloaded for games anyway).
- **RAM.** Basalt needs ~20 GB of the 32 GB. Without a cap, WSL kept ~12 GB of file cache from the downloads and the
  gateway unloaded Qwen4 for RAM pressure. `.wslconfig` caps WSL at 8 GB and returns its cache to Windows; the stack uses
  ~2-3 GB of it.

## Setup

1. WSL2 with Ubuntu, and `%USERPROFILE%\.wslconfig` (then `wsl --shutdown`):

   ```ini
   [wsl2]
   networkingMode=mirrored
   memory=8GB

   [experimental]
   autoMemoryReclaim=dropCache
   ```

   Mirrored networking puts WSL's ports on the PC's own LAN address, and WSL reaches the gateway on `127.0.0.1:8080`.

2. In Ubuntu:

   ```sh
   git clone https://github.com/egotv/open-cascade ~/open-cascade
   mkdir -p ~/oc-extras && cp run.sh supervise.sh kokoro_server.py call_test.py ~/oc-extras/   # from this folder
   chmod +x ~/oc-extras/*.sh
   cp ~/open-cascade/.env.example ~/open-cascade/.env
   ```

   Then set these in `~/open-cascade/.env` (and `chmod 600` it: it holds the gateway key):

   ```ini
   ACCEPT_LICENCES=turn-detector,parakeet,model,hosted
   MODEL_BASE_URL=http://127.0.0.1:8080/v1
   MODEL_API_KEY=<the gateway's api_key>
   MODEL_NAME=qwen4-35b-a3b
   MODEL_TEMPERATURE=0.7
   SPEECH_SECTION=1
   TTS_PROVIDER=openai-compatible
   TTS_BASE_URL=http://127.0.0.1:8302
   TTS_API_KEY=none
   TTS_VOICE=af_heart
   TTS_FORM=json
   TTS_SAMPLE_RATE=24000
   WEB_PORT=8090
   WEB_HOST=0.0.0.0
   ```

   `ACCEPT_LICENCES` records that you read and accepted the terms `./up.sh` shows: LiveKit's turn detector may only be
   used with LiveKit Agents, Parakeet is CC-BY-4.0 (credit NVIDIA). `hosted` is listed because `up.sh` treats any
   `openai-compatible` voice as a hosted service; here it is the local Kokoro server (Apache-2.0). Read the notice
   yourself before setting it. The default `MODEL_EXTRA_BODY` turns thinking off, which Basalt accepts.

3. Start it from Windows, so a hidden `wsl.exe` keeps the distro running (WSL stops an Ubuntu distro, background
   processes included, soon after its last `wsl.exe` exits, so `nohup ... &` inside WSL does not survive):

   ```powershell
   Start-Process wsl.exe -WindowStyle Hidden -ArgumentList '-d Ubuntu-24.04 -- bash -c "exec ~/oc-extras/supervise.sh >> ~/oc-extras/supervise.log 2>&1"'
   ```

   To stop it, end that `wsl.exe` or run `wsl --shutdown`. The first start downloads ~4 GB of Python packages and models. Open
   `http://127.0.0.1:8090` in a browser on the PC, type who should answer, press Call. Headphones help.

4. Check it: `~/open-cascade/.venv/bin/python ~/oc-extras/call_test.py` makes a scripted 4-line call and prints the
   reply gaps. Its own numbers run ~1 s high (it times when its audio is queued, not played); the agent's log has the
   real timings.

## From other devices on the LAN

A browser only gives a page the microphone on `localhost` or over HTTPS, and an HTTPS page can only reach the room server
over WSS. So other devices need an HTTPS reverse proxy (with a local domain and certificate) in front of two ports:

| path on your domain | to |
|---|---|
| `/rtc` and everything under it (WebSocket) | `http://<PC LAN address>:7880` (LiveKit signalling) |
| everything else | `http://<PC LAN address>:8090` (the page and its `/token`) |

Then set `LIVEKIT_PUBLIC_URL=wss://<your domain>` in `.env` so the page sends browsers there. Call audio does not go
through the proxy: browsers connect straight to the PC on TCP 7881 and UDP 7882 (`run.sh` makes LiveKit advertise the
PC's LAN address). `allow-lan.ps1` opens 8090, 7880, 7881 and 7882 to the PC's own subnet in the Hyper-V firewall that
WSL uses (elevated PowerShell, `-DryRun` to see the rules first).

The page has no login: anyone who can reach it can start calls (spending your CPU and GPU) and save voice clips. Keep it
on the LAN, or put authentication in the proxy.
