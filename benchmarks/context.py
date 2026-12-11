# usage: python benchmarks/context.py config.json
import json,requests,time,random,sys
key=json.load(open(sys.argv[1],encoding='utf-8-sig'))['api_key']; H={'Authorization':'Bearer '+key}
URL='http://127.0.0.1:8080/v1/chat/completions'; MODEL='qwen4-35b-a3b'
rng=random.Random(7)
words=("river engine copper lantern orbit meadow signal harbor quartz ledger falcon canyon tablet marble voltage pepper glacier "
       "compass thunder velvet archive beacon cobalt ember fossil garnet horizon island jasmine kernel lattice meteor nectar").split()
def filler(n_words):
    out=[]
    for i in range(n_words//12):
        out.append(f"Note {i}: the "+" ".join(rng.choice(words) for _ in range(10))+".")
    return " ".join(out)
def run(target_k):
    tag=rng.randint(0,10**9)
    body=filler(int(target_k*1000*0.62)) if target_k else ""
    msg=f"[run {tag}] Below is a log of notes.\n\n{body}\n\nIgnore the notes. Write a detailed 400-word essay about how lighthouses work."
    t0=time.time(); first=None; n=0; usage=None
    with requests.post(URL,headers=H,stream=True,timeout=1800,json={'model':MODEL,'messages':[{'role':'user','content':msg}],
            'max_tokens':400,'temperature':0.7,'reasoning_effort':'none','stream':True,'stream_options':{'include_usage':True}}) as r:
        r.raise_for_status()
        for line in r.iter_lines():
            if not line.startswith(b'data: ') or line==b'data: [DONE]': continue
            d=json.loads(line[6:])
            if d.get('usage'): usage=d['usage']
            for c in d.get('choices',[]):
                if (c.get('delta') or {}).get('content'):
                    if first is None: first=time.time()
    end=time.time(); p=usage['prompt_tokens']; g=usage['completion_tokens']
    res=dict(ctx=p,ttft=round(first-t0,2),prefill_tps=round(p/(first-t0)),gen=g,decode_tps=round((g-1)/(end-first),1))
    print(json.dumps(res),flush=True); return res
# warm up (model load)
run(0)
for k in [0,4,16,32,64,96,124]:
    run(k)
