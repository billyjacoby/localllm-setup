"""LAN inference gateway for a gaming PC. Games and Moonlight streams take priority over the models.

Machine-specific settings live in config.json (see config.example.json); tuning values are constants below.
Each model process belongs to the gateway's Windows job, so it cannot outlive the gateway.
"""
import asyncio
import ctypes
import json
import logging
import os
import secrets
import subprocess
import sys
import time
import winreg
from logging.handlers import RotatingFileHandler
from pathlib import Path

import aiohttp
import psutil
import pynvml
import win32pdh
from aiohttp import web

HOME = Path(__file__).resolve().parent
sys.path.insert(0, str(HOME / "third_party" / "strata"))
import winjob

CONFIG = json.loads((HOME / "config.json").read_text(encoding="utf-8-sig"))
KEY = CONFIG["api_key"]
if len(KEY) < 16 or KEY.startswith("CHANGE"):
    sys.exit("Set api_key in config.json to a long random value.")
QWEN4 = "qwen4-35b-a3b"
GEMMA = "gemma-4-e4b-it"
BASALT = CONFIG["basalt"]           # default model, required
STRATA = CONFIG.get("strata")       # optional coding model
LLAMA = CONFIG.get("llama_cpp")     # optional small model
QWEN = None
if STRATA:
    PROFILE = json.loads(Path(STRATA["profile"]).read_text(encoding="utf-8-sig"))
    QWEN = PROFILE["model_name"]
    if PROFILE.get("api_key") != KEY:
        sys.exit("api_key in config.json must match api_key in the Strata profile.")
LOG = logging.getLogger("lan")
LOG.setLevel(logging.INFO)
handler = RotatingFileHandler(HOME / "gateway.log", maxBytes=2_000_000, backupCount=2)
handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
LOG.addHandler(handler)
PORTS = {QWEN4: 17892}
if STRATA:
    PORTS[QWEN] = 17881
if LLAMA:
    PORTS[GEMMA] = 17882
# retired model ids still answered, by the model that replaced them (not listed in /v1/models)
ALIASES = CONFIG.get("aliases", {})
# Qwen4 sampling defaults for requests that leave them out (Qwen non-thinking/tool-call settings)
QWEN4_SAMPLING = ["--temperature", "0.6", "--top-p", "0.8", "--top-k", "20"]
# Basalt 0.7.1 + 2026-12-05 pack: DFlash 2 drafter (now costs ~0.5 GB of expert cache; structured output ~520 vs ~355 tok/s
# with MTP, prose ~5% slower); Basalt's own RAM guard off (the gateway floor guards RAM); one running request (the default
# 64 slots kept idle conversations' KV in VRAM, pushed experts to RAM and ran RAM out at 130k); 7 GiB of experts in RAM
# (5.6 GiB the card can't hold + prompt lend room: as fast as 9 and ~1 GB more RAM headroom)
# Qwen4 requests that run at once. 2026-12-09 test at 4: total chat ~250 -> ~370 (2) -> ~440 (4), structured ~520 -> ~580 -> ~600,
# but a finished long conversation keeps its KV in an idle slot's VRAM (Basalt only frees it under pool pressure), so later
# single requests ran ~110 tok/s instead of ~240 after a 130k prompt. Kept at 1; raise to share the engine across slots.
QWEN4_SLOTS = 1
QWEN4_RAM = ["--drafter", "dflash2", "--ram-reserve-mib", "0", "--resident-budget-gib", "7", "--max-running", str(QWEN4_SLOTS)]
CONTEXT_WINDOWS = {QWEN4: 131072}
IMAGE_MODELS = {QWEN4}
if STRATA:
    CONTEXT_WINDOWS[QWEN] = int(PROFILE["args"][PROFILE["args"].index("--max-context") + 1])
    if "--vision" in PROFILE["args"]:
        IMAGE_MODELS.add(QWEN)
if LLAMA:
    CONTEXT_WINDOWS[GEMMA] = 16384
    IMAGE_MODELS.add(GEMMA)
IDLE = 3600                     # other models unload after this long without a request
DEFAULT_MODEL = QWEN4           # kept loaded: never idled out, preloaded whenever nothing else runs
RAM_FLOOR_MIB = 1024            # unload when free RAM drops below this (no game running)
RAM_FLOOR_GAMING_MIB = 2048     # ... and below this while a game runs
PRELOAD_MIN_FREE_MIB = 14336    # free RAM needed before preloading DEFAULT_MODEL
PRELOAD_COOLDOWN = 600          # seconds to wait after a pressure/crash unload before preloading again
POST_GAME_DELAY = 600           # seconds with no game before preloading (covers restarts and launchers)
MAX_OUTSTANDING = 8
GAMES = HOME / "extra-game-processes.txt"


def windows_games():
    paths = set()
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"System\GameConfigStore\Children") as root:
            for idx in range(winreg.QueryInfoKey(root)[0]):
                try:
                    with winreg.OpenKey(root, winreg.EnumKey(root, idx)) as game:
                        paths.add(winreg.QueryValueEx(game, "MatchedExeFullPath")[0].lower())
                except OSError:
                    continue
    except OSError:
        pass
    return paths


APOLLO_LOGS = Path(CONFIG.get("apollo_logs", r"C:\Program Files\Apollo\config\logs"))


def streaming():
    # a Moonlight client on Apollo: its 4K virtual display and NVENC need VRAM, so a stream counts as a game.
    # (2026-12-08: the model held ~13 GB when a stream started, NVENC timed out, the stream stuttered and the driver hung)
    try:
        log = max(APOLLO_LOGS.glob("sunshine-*.log"), key=lambda f: f.stat().st_mtime)
        with log.open("rb") as f:
            f.seek(max(0, f.seek(0, 2) - 262144))
            tail = f.read()
    except (OSError, ValueError):
        return False
    # A stream ended from the host side (MoonDeck closing the app) logs "Session ended" without "CLIENT DISCONNECTED",
    # so count either as the end (2026-12-11: game mode stayed on for a day after such a stream).
    start = max(tail.rfind(b"CLIENT CONNECTED"), tail.rfind(b"New streaming session started"))
    end = max(tail.rfind(b"CLIENT DISCONNECTED"), tail.rfind(b"Session ended"))
    return start > end


def playing(known):
    steam_app = ""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as steam:
            app = winreg.QueryValueEx(steam, "RunningAppID")[0]
            if app:
                steam_app = "Steam app " + str(app)
    except OSError:
        pass
    extra = set(GAMES.read_text(encoding="utf-8-sig").lower().splitlines()) if GAMES.exists() else set()
    names = {Path(path).name for path in known} | extra | {"minecraft.windows.exe", "minecraft.exe", "robloxplayerbeta.exe", "fortniteclient-win64-shipping.exe"}
    games = {}
    for proc in psutil.process_iter(["name", "exe"]):
        name = (proc.info["name"] or "").lower()
        path = (proc.info["exe"] or "").lower()
        if (name in names or path in known or name.endswith("-win64-shipping.exe")
                or any(part in path for part in ("\\steamapps\\common\\", "\\xboxgames\\", "\\epic games\\", "\\gog galaxy\\games\\", "\\riot games\\", "\\ubisoft game launcher\\games\\"))
                or ("\\xbox\\" in path and "\\content\\" in path)):
            if name not in {"epicgameslauncher.exe", "epicwebhelper.exe", "riotclientservices.exe", "riotclientux.exe", "riotclientuxrender.exe"}:
                games[proc.pid] = name
    game = steam_app or ", ".join(sorted(set(games.values())))
    if not game and streaming():
        game = "Moonlight stream"
    return game, set(games)


MIB = 1024**2


def gpu_allocations():
    query = win32pdh.OpenQuery()
    try:
        counter = win32pdh.AddEnglishCounter(query, r"\GPU Process Memory(*)\Dedicated Usage")
        win32pdh.CollectQueryData(query)
        values = win32pdh.GetFormattedCounterArray(counter, win32pdh.PDH_FMT_LARGE)
    finally:
        win32pdh.CloseQuery(query)
    result = {}
    for instance, value in values.items():
        if instance.startswith("pid_"):
            pid = int(instance.split("_")[1])
            result[pid] = result.get(pid, 0) + value
    return result


def ram_allocations():
    return {proc.pid: proc.info["memory_info"].rss
            for proc in psutil.process_iter(["memory_info"]) if proc.info["memory_info"]}


def demand(current, baseline, excluded, games):
    growth = sum(max(0, size - baseline.get(pid, 0))
                 for pid, size in current.items() if pid not in excluded)
    game_use = sum(current.get(pid, 0) for pid in games - excluded)
    return max(growth, game_use) // MIB


def memory_pressure(root_pid, games, ram_before, gpu_before):
    try:
        children = psutil.Process(root_pid).children(recursive=True)
    except psutil.NoSuchProcess:
        return ""
    excluded = {os.getpid(), root_pid, *(child.pid for child in children)}
    ram_free = psutil.virtual_memory().available // MIB
    floor = RAM_FLOOR_GAMING_MIB if games else RAM_FLOOR_MIB
    if ram_free < floor and demand(ram_allocations(), ram_before, excluded, games) >= 512:
        return f"RAM pressure from other processes ({ram_free} MiB available)"
    pynvml.nvmlInit()
    try:
        card = pynvml.nvmlDeviceGetHandleByIndex(0)
        vram_free = pynvml.nvmlDeviceGetMemoryInfo(card).free // MIB
    finally:
        pynvml.nvmlShutdown()
    if vram_free < 1024:
        current = gpu_allocations()
        if gpu_before is None:
            gpu_before = current
        if demand(current, gpu_before, excluded, games) >= 256:
            return f"VRAM pressure from other processes ({vram_free} MiB free)"
    return ""


class Pool:
    def __init__(self):
        self.game = "checking"
        self.proc = None
        self.model = None
        self.active = 0
        self.last = time.monotonic()
        self.lock = asyncio.Lock()
        self.turns = asyncio.Condition(self.lock)
        self.waiting = []
        self.backoff_until = 0.0

    async def stop(self, reason):
        if self.proc:
            proc = self.proc
            if proc.poll() is None:
                # Scheduled-task containment can leave the Python launcher outside the job.
                # Snapshot its children before ending it so an engine cannot retain the GPU.
                try:
                    root = psutil.Process(proc.pid)
                    tree = [root, *root.children(recursive=True)]
                except psutil.NoSuchProcess:
                    tree = []
                winjob.terminate()
                for child in tree:
                    try:
                        child.kill()
                    except psutil.NoSuchProcess:
                        pass
                await asyncio.to_thread(proc.wait, 10)
                _, alive = await asyncio.to_thread(psutil.wait_procs, tree, 10)
                if alive:
                    raise RuntimeError("Backend process tree did not exit")
            self.proc = self.model = None
            LOG.info("Backend stopped (%s)", reason)

    async def notify(self):
        from winrt.windows.data.xml.dom import XmlDocument
        from winrt.windows.ui.notifications import ToastNotification, ToastNotificationManager
        try:
            xml = XmlDocument()
            xml.load_xml('<toast duration="long"><visual><binding template="ToastGeneric"><text>Game detected</text><text>The local model is finishing its current reply. New requests are paused. The model can stay loaded while the game has enough memory.</text></binding></visual><audio silent="true"/></toast>')
            toast = ToastNotification(xml)
            toast.tag = "game-handoff"
            notifier = ToastNotificationManager.create_toast_notifier("LlmGameGateway")
            notifier.show(toast)
            LOG.info("Windows accepted the game handoff notification (setting %s)", notifier.setting)
        except Exception:
            LOG.exception("Windows notification failed")

    async def watch(self):
        last_refresh = 0
        consecutive = 0
        last_error = None
        while True:
            try:
                if time.monotonic() - last_refresh > 60 or not last_refresh:
                    known = await asyncio.to_thread(windows_games)
                    last_refresh = time.monotonic()
                game, pids = await asyncio.to_thread(playing, known)
            except Exception:
                LOG.exception("Game detection unavailable")
                game, pids = "detection unavailable", set()
            if game != self.game:
                LOG.info("Game state: %s", game or "available")
                consecutive = 0
                if self.game and not game:
                    self.backoff_until = max(self.backoff_until, time.monotonic() + POST_GAME_DELAY)
            if game and not self.game and self.active:
                asyncio.create_task(self.notify())
            async with self.turns:
                self.game = game
                if game:
                    self.turns.notify_all()
            reason = ""
            sample = (self.proc, self.last)
            if self.proc and not self.active:
                try:
                    reason = await asyncio.to_thread(memory_pressure, self.proc.pid, pids, self.ram_before, self.gpu_before)
                    last_error = None
                except Exception as exc:
                    if str(exc) != last_error:
                        LOG.exception("Memory telemetry unavailable")
                        last_error = str(exc)
            if sample != (self.proc, self.last):
                reason = ""
            consecutive = consecutive + 1 if reason else 0
            async with self.lock:
                now = time.monotonic()
                if self.game and self.proc and not self.active:
                    # games size their VRAM budget at launch: free the card at once, don't wait for pressure
                    await self.stop("game started")
                    self.backoff_until = max(self.backoff_until, now + POST_GAME_DELAY)
                elif not self.active and self.proc and self.proc.poll() is not None:
                    await self.stop(f"exited with code {self.proc.poll()}")
                    self.backoff_until = now + PRELOAD_COOLDOWN
                elif not self.active and consecutive >= 3:
                    await self.stop(reason)
                    self.backoff_until = now + PRELOAD_COOLDOWN
                elif not self.active and self.model != DEFAULT_MODEL and now - self.last >= IDLE:
                    await self.stop("idle")
                if (not self.game and self.proc is None and not self.active and not self.waiting
                        and now >= self.backoff_until):
                    free = psutil.virtual_memory().available // MIB
                    if free >= PRELOAD_MIN_FREE_MIB:
                        LOG.info("Preloading %s (%s MiB RAM available)", DEFAULT_MODEL, free)
                        self.start_model(DEFAULT_MODEL)
                        self.last = now
            await asyncio.sleep(1)

    def start_model(self, model):
        self.ram_before = ram_allocations()
        try:
            self.gpu_before = gpu_allocations()
        except Exception:
            self.gpu_before = None
            LOG.exception("Could not sample GPU usage before model load")
        port = PORTS[model]
        env = dict(os.environ, PYTHONUTF8="1", PYTHONUNBUFFERED="1")
        if model == QWEN:
            folder = Path(STRATA["folder"])
            cmd = [str(folder / ".venv/Scripts/python.exe"), str(folder / "serve/server.py"), "--engine", "strata", "--config", STRATA["profile"], "--host", "127.0.0.1", "--port", str(port)]
        elif model == QWEN4:
            # Qwen4-35B-A3B on the Basalt 0.7.1 release with the 2026-12-05 pack (int8 dense, FP8 hyper-connections, IQ4_NL n-gram
            # table); --vision dynamic reads images on the GPU
            runtime = Path(BASALT["runtime"])
            env["BASALT_GATEWAY_KEY"] = KEY
            env["BASALT_RUNTIME"] = str(runtime)
            cmd = [str(runtime / "venv/Scripts/python.exe"), str(HOME / "launch_qwen4.py"),
                   "--engine-bin", str(runtime / "bin/basalt.exe"),
                   "--model", BASALT["model"],
                   "--alias", model, "--host", "127.0.0.1", "--port", str(port),
                   "--max-context", str(CONTEXT_WINDOWS[model]), "--kv", "int8", "--vision", "dynamic", *QWEN4_SAMPLING, *QWEN4_RAM]
        else:
            env["PATH"] = os.pathsep.join([*LLAMA.get("dll_folders", []), env["PATH"]])
            env["LLAMA_API_KEY"] = KEY
            cmd = [LLAMA["server"], "-m", LLAMA["model"], "--mmproj", LLAMA["mmproj"], "--alias", GEMMA, "--host", "127.0.0.1", "--port", str(port), "-c", str(CONTEXT_WINDOWS[GEMMA]), "-ngl", "99"]
        with (HOME / "backend.log").open("a", encoding="utf8") as log:
            proc = winjob.start_contained(cmd, cwd=STRATA["folder"] if model == QWEN else HOME, env=env, stdout=log, stderr=subprocess.STDOUT,
                                    creationflags=subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS)

        self.proc, self.model = proc, model
        LOG.info("Starting %s", model)

    async def acquire(self, model):
        async with self.turns:
            if self.game:
                raise web.HTTPServiceUnavailable(text="Gaming has priority. Retry after the game exits.", headers={"Retry-After": "10"})
            if self.active + len(self.waiting) >= MAX_OUTSTANDING:
                raise web.HTTPServiceUnavailable(text="All request slots are busy. Retry shortly.", headers={"Retry-After": "5"})
            ticket = object()
            self.waiting.append(ticket)
            try:
                def ready():
                    if self.game:
                        return True
                    if self.waiting[0] is not ticket:
                        return False
                    if not self.active:
                        return True
                    # Share a running Qwen4 engine across its slots; anything else waits for an idle backend.
                    return (model == QWEN4 == self.model and self.active < QWEN4_SLOTS
                            and self.proc is not None and self.proc.poll() is None)
                await self.turns.wait_for(ready)
                if self.game:
                    raise web.HTTPServiceUnavailable(text="Gaming has priority. Retry after the game exits.", headers={"Retry-After": "10"})
            finally:
                self.waiting.remove(ticket)
                self.turns.notify_all()
            if not self.active and (self.model != model or self.proc is None or self.proc.poll() is not None):
                await self.stop("model switch")
                self.start_model(model)
            self.active += 1
            return self.proc


pool = Pool()


async def route(req):
    if req.path in ("/", "/health") and req.method == "GET":
        if req.path == "/":
            return web.FileResponse(HOME / "chat.html")
        return web.json_response({"idle_timeout_seconds": IDLE, "default_model": DEFAULT_MODEL, "models": list(CONTEXT_WINDOWS), "available": not bool(pool.game), "gaming": bool(pool.game), "finishing_turn": bool(pool.game and pool.active), "backend": pool.model,
                                  "active_requests": pool.active, "queued_requests": len(pool.waiting), "max_outstanding_requests": MAX_OUTSTANDING})
    token = req.headers.get("Authorization", "").removeprefix("Bearer ") or req.headers.get("x-api-key", "")
    if not secrets.compare_digest(token.encode(), KEY.encode()):
        raise web.HTTPUnauthorized(text="Valid API key required.")
    if req.path == "/v1/models" and req.method == "GET":
        return web.json_response({"object": "list", "data": [
            {"id": model, "object": "model", "owned_by": "local",
             "context_length": limit, "max_model_len": limit, "contextWindow": limit,
             "architecture": {"input_modalities": ["text", "image"] if model in IMAGE_MODELS else ["text"]},
             "supported_parameters": ["reasoning_effort"] if model in (QWEN, QWEN4) else []}
            for model, limit in CONTEXT_WINDOWS.items()
        ]})
    if req.path not in ("/v1/chat/completions", "/v1/responses", "/v1/messages", "/v1/completions") or req.method != "POST":
        raise web.HTTPNotFound()
    body = await req.read()
    try:
        data = json.loads(body)
        model = data["model"]
        if isinstance(model, str) and model in ALIASES:
            model = data["model"] = ALIASES[model]
            body = json.dumps(data).encode()
        if not isinstance(model, str) or model not in PORTS:
            raise ValueError
    except (ValueError, KeyError, TypeError):
        raise web.HTTPBadRequest(text="Choose a model from /v1/models.")
    proc = await pool.acquire(model)
    try:
        session = req.app["client"]
        base = f"http://127.0.0.1:{PORTS[model]}"
        deadline = time.monotonic() + 290
        attempts = 1
        while time.monotonic() < deadline:
            exit_code = proc.poll()
            if exit_code is not None:
                LOG.warning("%s exited before accepting the request (code %s, attempt %s)", model, exit_code, attempts)
                if attempts >= 2:
                    raise web.HTTPServiceUnavailable(text="Model failed to start twice. See backend.log.", headers={"Retry-After": "5"})
                async with pool.lock:
                    if pool.game:
                        raise web.HTTPServiceUnavailable(text="Gaming has priority. Retry after the game exits.", headers={"Retry-After": "10"})
                    if pool.proc is proc:
                        pool.start_model(model)
                    proc = pool.proc
                attempts += 1
                continue
            try:
                async with session.get(base + "/health", headers={"Authorization":"Bearer " + KEY}, timeout=aiohttp.ClientTimeout(total=2)) as probe:
                    if probe.status == 200:
                        break
            except (aiohttp.ClientError, asyncio.TimeoutError):
                pass
            await asyncio.sleep(.3)
        else:
            raise web.HTTPServiceUnavailable(text="Model startup exceeded the time limit.")
        headers = {"Content-Type":"application/json", "Authorization":"Bearer " + KEY, "Accept-Encoding":"identity"}
        async with session.post(base + req.path, data=body, headers=headers) as reply:
            out = web.StreamResponse(status=reply.status, headers={"Content-Type":reply.headers.get("Content-Type","application/json"), "Cache-Control":"no-store"})
            await out.prepare(req)
            async for block in reply.content.iter_any():
                await out.write(block)
            await out.write_eof()
            return out
    except aiohttp.ClientError as exc:
        raise web.HTTPServiceUnavailable(text="Model connection interrupted.") from exc
    finally:
        async with pool.turns:
            pool.active -= 1
            pool.last = time.monotonic()
            pool.turns.notify_all()


async def lifecycle(app):
    ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=None, sock_connect=3)) as client:
        app["client"] = client
        monitor = asyncio.create_task(pool.watch())
        try:
            yield
        finally:
            monitor.cancel()
            await asyncio.gather(monitor, return_exceptions=True)
            await pool.stop("shutdown")
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)


if __name__ == "__main__":
    app = web.Application(client_max_size=32*1024*1024)
    app.cleanup_ctx.append(lifecycle)
    app.router.add_route("*", "/{path:.*}", route)
    web.run_app(app, host=CONFIG.get("listen", ["127.0.0.1"]), port=CONFIG.get("port", 8080), print=None, access_log=None, handler_cancellation=True)
