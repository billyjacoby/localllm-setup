# usage: python benchmarks/concurrency.py config.json
import json, sys, time, threading, requests
key = json.load(open(sys.argv[1], encoding="utf-8-sig"))["api_key"]
H = {"Authorization": "Bearer " + key}
GW = "http://127.0.0.1:8080/v1/chat/completions"
BE = GW  # point at http://127.0.0.1:17892 to test more Basalt slots than QWEN4_SLOTS lets through
PROMPTS = {
    "struct": ["Return only a JSON array of 25 objects describing fictional smart-home devices in house #%d. Each object has keys "
               "id (int), name, room, type, online (bool), battery_pct (int), firmware (string), last_seen (ISO time)."],
    "chat": ["Explain, in a friendly detailed way, how %s works, with examples. About 600 words."],
}
TOPICS = ["a refrigerator", "TCP congestion control", "sourdough fermentation", "a jet engine", "compound interest",
          "the immune system", "GPS positioning", "a mechanical watch"]

def one(url, kind, i, out):
    p = PROMPTS[kind][0] % (TOPICS[i % 8] if kind == "chat" else i + 1)
    t0 = time.time()
    r = requests.post(url, headers=H, timeout=900, json={"model": "qwen4-35b-a3b", "reasoning_effort": "none",
        "max_tokens": 1200, "messages": [{"role": "user", "content": p}]})
    r.raise_for_status()
    out[i] = (r.json()["usage"]["completion_tokens"], t0, time.time())

def run(n, kind):
    out = [None] * n
    ts = [threading.Thread(target=one, args=(BE, kind, i, out)) for i in range(n)]
    t0 = time.time()
    for t in ts: t.start()
    for t in ts: t.join()
    wall = time.time() - t0
    toks = sum(o[0] for o in out)
    per = [round(o[0] / (o[2] - o[1]), 1) for o in out]
    print(json.dumps({"kind": kind, "n": n, "total_tokens": toks, "wall_s": round(wall, 1),
                      "aggregate_tps": round(toks / wall, 1), "per_request_tps": per}), flush=True)

# warm through the gateway so it loads the model
requests.post(GW, headers=H, timeout=900, json={"model": "qwen4-35b-a3b", "reasoning_effort": "none", "max_tokens": 50,
              "messages": [{"role": "user", "content": "hi"}]}).raise_for_status()
for kind in ("chat", "struct"):
    run(1, kind)  # warm-up for adaptive tier
    for n in (1, 2, 4):
        run(n, kind)
