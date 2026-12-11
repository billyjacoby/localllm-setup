"""Kokoro-82M (Apache-2.0) as an OpenAI-style voice for open-cascade, on the CPU: no VRAM, so Qwen4 keeps the whole card.
open-cascade's own fast voice (Breeze TTS 2) needs ~8 GB of VRAM, and its Qwen3-TTS preset path ran slower than real time
on an RTX 5080 (2026-12-11: 4.3 s to make 1.8 s of audio), so the agent uses this instead:
    TTS_PROVIDER=openai-compatible  TTS_BASE_URL=http://127.0.0.1:8302  TTS_VOICE=af_heart  TTS_FORM=json  TTS_SAMPLE_RATE=24000
Run (downloads ~340 MB of model files next to this script on first start):
    uv run --python 3.12 --with kokoro-onnx==0.5.0 --with aiohttp python kokoro_server.py [--port 8302]
POST /v1/audio/speech {"input", "voice", "speed"?} -> 16-bit mono PCM at 24 kHz. GET /health -> ok.
"""
import argparse
import asyncio
import os
import time
import urllib.request
from pathlib import Path

import numpy as np
from aiohttp import web
from kokoro_onnx import Kokoro

HERE = Path(os.environ.get("KOKORO_DIR", Path(__file__).resolve().parent / "kokoro"))
FILES = {
    "kokoro-v1.0.onnx": "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.onnx",
    "voices-v1.0.bin": "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin",
}


def load() -> Kokoro:
    HERE.mkdir(parents=True, exist_ok=True)
    for name, url in FILES.items():
        if not (HERE / name).exists():
            print(f"downloading {name}", flush=True)
            urllib.request.urlretrieve(url, HERE / (name + ".part"))
            (HERE / (name + ".part")).rename(HERE / name)
    return Kokoro(str(HERE / "kokoro-v1.0.onnx"), str(HERE / "voices-v1.0.bin"))


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8302)
    p.add_argument("--voice", default="af_heart")
    args = p.parse_args()
    kokoro = load()
    voices = set(kokoro.get_voices())
    lock = asyncio.Lock()  # one sentence at a time: onnxruntime already uses every core

    def speak(text: str, voice: str, speed: float) -> bytes:
        samples, _rate = kokoro.create(text, voice=voice, speed=speed, lang="en-us")
        return (np.clip(samples, -1, 1) * 32767).astype(np.int16).tobytes()

    speak("Warming up.", args.voice, 1.0)

    async def speech(req: web.Request) -> web.StreamResponse:
        body = await req.json()
        text = str(body.get("input", "")).strip()
        voice = body.get("voice") or args.voice
        if voice not in voices:
            return web.json_response({"error": f"unknown voice {voice!r}"}, status=400)
        if not text:
            return web.Response(body=b"", content_type="application/octet-stream")
        t = time.perf_counter()
        async with lock:
            pcm = await asyncio.to_thread(speak, text, voice, float(body.get("speed", 1.0)))
        print(f"{time.perf_counter() - t:.2f} s for {len(pcm) / 48000:.2f} s of audio: {text[:60]!r}", flush=True)
        return web.Response(body=pcm, content_type="application/octet-stream")

    async def health(_req: web.Request) -> web.Response:
        return web.Response(text="ok")

    async def list_voices(_req: web.Request) -> web.Response:
        return web.json_response(sorted(voices))

    app = web.Application()
    app.add_routes([web.post("/v1/audio/speech", speech), web.get("/health", health), web.get("/voices", list_voices)])
    print(f"kokoro on http://{args.host}:{args.port}", flush=True)
    web.run_app(app, host=args.host, port=args.port, print=None)


if __name__ == "__main__":
    main()
