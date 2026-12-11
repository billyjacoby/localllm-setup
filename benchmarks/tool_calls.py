# usage: python benchmarks/tool_calls.py config.json
import json, sys, time, urllib.request
key = json.load(open(sys.argv[1], encoding="utf-8-sig"))["api_key"]
def call(body):
    r = urllib.request.Request("http://127.0.0.1:8080/v1/chat/completions", json.dumps(body).encode(), {"Content-Type": "application/json", "Authorization": "Bearer " + key})
    return json.load(urllib.request.urlopen(r, timeout=300))
tools = [{"type":"function","function":{"name":"get_weather","description":"Current weather for a city","parameters":{"type":"object","properties":{"city":{"type":"string"}},"required":["city"]}}},
         {"type":"function","function":{"name":"set_light","description":"Turn a smart light on or off","parameters":{"type":"object","properties":{"room":{"type":"string"},"on":{"type":"boolean"}},"required":["room","on"]}}}]
ok = 0
for i in range(10):
    t = time.time()
    out = call({"model":"qwen4-35b-a3b","reasoning_effort":"none","tools":tools,"messages":[{"role":"user","content":"What's the weather in Boston, and turn off the kitchen light."}]})
    calls = out["choices"][0]["message"].get("tool_calls") or []
    got = sorted((c["function"]["name"], json.dumps(json.loads(c["function"]["arguments"]), sort_keys=True)) for c in calls)
    good = got == sorted([("get_weather", json.dumps({"city":"Boston"})), ("set_light", json.dumps({"on":False,"room":"kitchen"}, sort_keys=True))])
    ok += good
    print(i, "OK" if good else "MISS", round(time.time()-t,2), got if not good else "")
print(f"{ok}/10 correct")
