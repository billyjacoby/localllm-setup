# usage: python benchmarks/long_prompt_recall.py config.json
import json, random, sys, requests
key = json.load(open(sys.argv[1], encoding="utf-8-sig"))["api_key"]
rng = random.Random(3)
words = "river engine copper lantern orbit meadow signal harbor quartz ledger falcon canyon tablet marble voltage".split()
for n_words in (800, 2500, 6000, 15000):
    notes = " ".join(f"Note {i}: " + " ".join(rng.choice(words) for _ in range(10)) + "." for i in range(n_words // 12))
    secret = rng.choice(["PINEAPPLE", "SATURN", "HELIOTROPE", "GRANITE"])
    msg = f"Here are some notes.\n\n{notes}\n\nIgnore the notes. Final instruction: reply with exactly one word, {secret}, in capitals, and nothing else."
    r = requests.post("http://127.0.0.1:8080/v1/chat/completions", headers={"Authorization": "Bearer " + key}, timeout=600,
                      json={"model": "qwen4-35b-a3b", "reasoning_effort": "none", "max_tokens": 20, "temperature": 0,
                            "messages": [{"role": "user", "content": msg}]}).json()
    out = r["choices"][0]["message"]["content"].strip()
    print(r["usage"]["prompt_tokens"], "tokens ->", repr(out[:60]), "OK" if out.strip(".").upper() == secret else "WRONG (wanted %s)" % secret)
