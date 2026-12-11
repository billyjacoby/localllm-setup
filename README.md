# LLM Game Gateway

Serves local LLMs to your LAN from a Windows gaming PC, and gets out of the way when you play.

It is one OpenAI-compatible address in front of up to three model engines. It runs one model at a time, keeps the default model loaded while the PC is free, and unloads it when a game or a Moonlight stream starts.

Built for and tuned on an RTX 5080 (16 GB), Ryzen 5 5600X and 32 GB of RAM. Windows and NVIDIA only.

## What's in here

| File | What it does |
| --- | --- |
| `gateway.py` | The gateway: API, request queue, game mode, memory guard, model launch settings |
| `launch_qwen4.py` | Starts Basalt's server without putting the API key on the command line |
| `chat.html` | Small chat page, served at `/` |
| `control_panel.py` | Small window showing the status and LAN address, with a button to copy the API key |
| `scripts/install-task.ps1` | Runs the gateway at logon and restarts it if it fails |
| `scripts/allow-lan.ps1` | Firewall rules that open the port to your LAN only |
| `benchmarks/` | The scripts behind the numbers below |
| `open-cascade/` | Voice calls in the browser ([open-cascade](https://github.com/egotv/open-cascade) in WSL2, using Qwen4 through the gateway), with a ~1.9 s reply gap. See [its README](open-cascade/README.md) |
| `examples/` | Strata profile for the optional coding model |
| `third_party/strata/` | `winjob.py` from Strata (MIT), which ties engine processes to the gateway |

Engines and model files are not included.

## Game mode

The gateway checks once a second for:

- a running Steam app
- programs in the usual Steam, Xbox, Epic, GOG, Riot and Ubisoft game folders, and games Windows itself has recorded
- process names listed in `extra-game-processes.txt` (optional, one per line, next to `gateway.py`)
- a Moonlight client connected to Apollo, read from Apollo's newest log. A stream counts as over at `CLIENT DISCONNECTED` or at `Session ended`. A stream closed from the PC side (for example MoonDeck quitting the app) logs only `Session ended`, and before this was handled game mode stayed on until the next stream.

When it finds one:

1. New and queued requests get a `503` with `Retry-After`.
2. A reply already being written is allowed to finish, and Windows shows a notification.
3. The model is unloaded as soon as it is idle. Games decide how much VRAM to use at launch, so waiting for memory pressure is too late.
4. After the game closes, the default model loads again 10 minutes later if at least 14 GB of RAM is free. A request in the meantime loads it straight away.

Streams count as games because the virtual display and the video encoder need VRAM. With a model holding about 13 GB, our stream stuttered and the NVIDIA driver hung.

Outside games, the gateway also unloads an idle model if other programs run the PC short of RAM or VRAM.

## Models

| Role | Model id | Engine | Needed? |
| --- | --- | --- | --- |
| Default | `qwen4-35b-a3b` | [Basalt](https://github.com/jesdga95/basalt) 0.7.1 | Yes |
| Coding | `qwen3.8-flash-next-coder-iq1_m` | [Strata](https://github.com/Niko1221/Strata) | Optional |
| Small | `gemma-4-e4b-it` | llama.cpp | Optional |

## Setup

You need Python 3.12 and a current NVIDIA driver.

1. Download the Basalt 0.7.1 Windows release and unzip it. In its folder, create the environment the gateway expects:

   ```powershell
   py -3.12 -m venv venv
   venv\Scripts\pip install -r requirements.txt
   ```

2. Download `Qwen4-35B-A3B-NVFP4.basalt` (about 34 GB) from [jesdga/Qwen4-35B-A3B-Basalt](https://huggingface.co/jesdga/Qwen4-35B-A3B-Basalt).

3. In this folder:

   ```powershell
   py -3.12 -m venv .venv
   .venv\Scripts\pip install -r requirements.txt
   Copy-Item config.example.json config.json
   py -c "import secrets; print(secrets.token_urlsafe(32))"
   ```

4. Edit `config.json`: paste the generated key into `api_key` and set the two `basalt` paths. Git ignores this file.

5. Try it, then open `http://127.0.0.1:8080`:

   ```powershell
   .venv\Scripts\python gateway.py
   ```

   It prints nothing. Look in `gateway.log` for what the gateway is doing and `backend.log` for the engine.

6. Stop it with Ctrl+C. To run it at every logon, run `scripts\install-task.ps1` from an elevated PowerShell.

### Use it from other devices

Add this PC's LAN address to `listen` in `config.json`, for example `["127.0.0.1", "192.168.1.50"]`, and restart the gateway. Then, from an elevated PowerShell:

```powershell
scripts\allow-lan.ps1 -Address 192.168.1.50 -DryRun   # shows the rules
scripts\allow-lan.ps1 -Address 192.168.1.50
```

Give the PC a fixed address in your router. Traffic is plain HTTP, so don't forward the port to the internet.

Point clients at `http://192.168.1.50:8080/v1` with your API key. `/v1/chat/completions`, `/v1/completions`, `/v1/responses`, `/v1/messages` and `/v1/models` work. `/health` and the chat page need no key; they show the status and model names only.

### Optional models

Replace the `null` values in `config.json`:

```json
"strata": {
  "folder": "C:\\llm\\Strata\\terminal",
  "profile": "C:\\llm\\Strata\\terminal\\strata-coder-iq1_m.json"
},
"llama_cpp": {
  "server": "C:\\llm\\llama.cpp\\llama-server.exe",
  "model": "C:\\llm\\gemma-4-E4B-it-Q4_K_M.gguf",
  "mmproj": "C:\\llm\\mmproj-gemma-4-E4B-it.gguf",
  "dll_folders": []
}
```

The Strata profile's `api_key` must match the one in `config.json`. `examples/strata-coder-iq1_m.json` shows the settings we use. `dll_folders` is for CUDA libraries kept outside the llama.cpp folder. `aliases` maps old model ids to current ones, such as `{"old-model": "qwen4-35b-a3b"}`.

## Qwen4 settings

These are constants near the top of `gateway.py`. They suit 16 GB of VRAM and 32 GB of RAM, so revisit them on other hardware.

| Setting | Why |
| --- | --- |
| `--drafter dflash2` | Structured output ~520 tok/s, against ~355 with the MTP drafter. Prose is about 5% slower. |
| `--max-running 1` | See below |
| `--resident-budget-gib 7` | Experts kept in RAM. As fast as 9, with about 1 GB more RAM free. |
| `--ram-reserve-mib 0` | Turns off Basalt's own RAM guard, because the gateway has one |
| `--kv int8`, 131,072 context | 262,144 also worked, but left only ~0.5 GB of RAM free and slowed prompts over ~130k tokens |

**Parallel requests:** `QWEN4_SLOTS` sets how many Qwen4 requests run at once. Total speed at 4 slots:

| Requests at once | Chat, total tok/s | Structured output, total tok/s |
| --- | ---: | ---: |
| 1 | ~250 | ~520 |
| 2 | 260–370 | ~570 |
| 4 | 410–445 | ~600 |

We keep it at 1. With more slots, Basalt leaves a finished conversation's memory on the GPU, and after a 130k-token prompt later single chats ran at ~110 tok/s instead of ~240.

## Benchmarks

With the gateway running and no game open:

```powershell
.venv\Scripts\pip install -r benchmarks\requirements.txt
.venv\Scripts\python benchmarks\context.py config.json
```

The scripts expect port 8080. The first runs after a load are slower while Basalt settles which experts to keep on the GPU.
