# usage: python benchmarks/structured.py config.json
import json, sys, time, requests
key = json.load(open(sys.argv[1], encoding="utf-8-sig"))["api_key"]
H = {"Authorization": "Bearer " + key}
prompt = ("Return only a JSON array of 25 objects describing fictional smart-home devices. Each object has keys "
          "id (int), name, room, type, online (bool), battery_pct (int), firmware (string), last_seen (ISO time).")
for i in range(3):
    t0 = time.time(); first = None; usage = None
    with requests.post("http://127.0.0.1:8080/v1/chat/completions", headers=H, stream=True, timeout=600, json={
            "model": "qwen4-35b-a3b", "reasoning_effort": "none", "max_tokens": 1500, "stream": True,
            "stream_options": {"include_usage": True}, "messages": [{"role": "user", "content": prompt}]}) as r:
        for line in r.iter_lines():
            if not line.startswith(b"data: ") or line == b"data: [DONE]": continue
            d = json.loads(line[6:])
            if d.get("usage"): usage = d["usage"]
            for c in d.get("choices", []):
                if (c.get("delta") or {}).get("content") and first is None: first = time.time()
    end = time.time(); g = usage["completion_tokens"]
    print(json.dumps({"structured_gen_tokens": g, "decode_tps": round((g - 1) / (end - first), 1)}), flush=True)
