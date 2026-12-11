"""A scripted call against a running open-cascade: joins as a caller, plays lines, times each reply.
Reply gap = the end of the caller's line to the first audible audio from the agent (what a caller waits through).
    ~/open-cascade/.venv/bin/python call_test.py [--page http://127.0.0.1:8090] [--voice am_adam]
The caller's lines are spoken by the Kokoro server (kokoro_server.py on 127.0.0.1:8302).
"""
import argparse
import asyncio
import json
import time
import urllib.request

import numpy as np
from livekit import rtc

RATE = 24000
LINES = [
    "Hey, sorry, I'm here. Long day.",
    "Ugh, my car broke down on the way to work and I had to get it towed.",
    "Yeah, it's the transmission I think. Do you know anything about cars?",
    "Okay, I gotta go. Talk later, bye!",
]


def post(url: str, body: dict) -> bytes:
    req = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
    return urllib.request.urlopen(req, timeout=60).read()


async def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--page", default="http://127.0.0.1:8090")
    p.add_argument("--kokoro", default="http://127.0.0.1:8302")
    p.add_argument("--voice", default="am_adam")
    p.add_argument("--prompt", default="You are Sam, the caller's easygoing friend. You like cars and bad puns.")
    args = p.parse_args()
    lines = [np.frombuffer(post(args.kokoro + "/v1/audio/speech", {"input": t, "voice": args.voice}), np.int16) for t in LINES]
    await asyncio.sleep(5)  # let the CPU settle after making the lines: the agent is offered the call the moment we join
    grant = json.loads(post(args.page + "/token", {"prompt": args.prompt}))

    room = rtc.Room()
    heard: list[float] = []  # times the agent's audio was audible

    async def listen(track: rtc.Track) -> None:
        async for ev in rtc.AudioStream(track, sample_rate=RATE, num_channels=1):
            if np.abs(np.frombuffer(ev.frame.data, np.int16)).max() > 500:
                heard.append(time.perf_counter())

    @room.on("track_subscribed")
    def _on_track(track, *_):
        if track.kind == rtc.TrackKind.KIND_AUDIO:
            asyncio.ensure_future(listen(track))

    await room.connect(grant["url"], grant["token"])
    source = rtc.AudioSource(RATE, 1)
    # the agent listens to microphone tracks only, as a browser publishes them
    await room.local_participant.publish_track(rtc.LocalAudioTrack.create_audio_track("mic", source),
                                               rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE))
    chunk = RATE // 100  # 10 ms frames

    async def play(pcm: np.ndarray) -> None:
        for i in range(0, len(pcm), chunk):
            part = pcm[i:i + chunk]
            part = np.pad(part, (0, chunk - len(part)))
            await source.capture_frame(rtc.AudioFrame(part.tobytes(), RATE, 1, chunk))

    async def quiet_until_agent_done(limit: float) -> None:  # send silence until the agent has been quiet for 1.5 s
        start = time.perf_counter()
        while time.perf_counter() - start < limit:
            await play(np.zeros(chunk * 10, np.int16))
            if heard and time.perf_counter() - heard[-1] > 1.5 and heard[-1] > start:
                return

    t0 = time.perf_counter()
    await quiet_until_agent_done(20)
    print(f"greeting: first audio {heard[0] - t0:.2f} s after joining" if heard else "no greeting heard")
    gaps = []
    for text, pcm in zip(LINES, lines):
        await play(pcm)
        end = time.perf_counter()
        await quiet_until_agent_done(20)
        reply = [t for t in heard if t > end]
        gap = reply[0] - end if reply else None
        gaps.append(gap)
        print(f"{'no reply' if gap is None else f'{gap:.2f} s'}  after: {text}")
    got = [g for g in gaps if g is not None]
    if got:
        print(f"reply gap median {sorted(got)[len(got) // 2]:.2f} s, max {max(got):.2f} s, {len(got)}/{len(gaps)} answered")
    await room.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
