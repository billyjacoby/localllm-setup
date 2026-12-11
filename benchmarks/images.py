# usage: images.py http://127.0.0.1:8080 config.json LABEL qwen4-35b-a3b "C:\\photos\\*.jpg"
import requests,json,time,base64,io,sys,glob
from pathlib import Path
from PIL import Image
url,cfg,label=sys.argv[1],sys.argv[2],sys.argv[3]
c=json.loads(Path(cfg).read_text(encoding='utf-8-sig')); H={'Authorization':'Bearer '+c['api_key']}; model=sys.argv[4]
t0=time.time()
while True:
    try:
        if requests.get(url+'/v1/models',headers=H,timeout=3).ok: break
    except Exception: pass
    if time.time()-t0>900: sys.exit('server never came up')
    time.sleep(2)
print('ready after',round(time.time()-t0),'s',flush=True)
files=sorted(glob.glob(sys.argv[5]))[:5]
P='You are summarizing a security camera frame. In 2-3 sentences, describe the scene, then list every person, vehicle and animal with position, appearance (clothing/colour/type) and what they are doing. Mention any readable text. Do not guess beyond what is visible.'
# warm the text path once so the first image timing is the reader, not engine warm-up
requests.post(url+'/v1/chat/completions',headers=H,json={'model':model,'messages':[{'role':'user','content':'ok'}],'max_tokens':4,'reasoning_effort':'none'},timeout=600)
times=[]
for p in files:
    im=Image.open(p).convert('RGB'); im.thumbnail((1920,1080)); b=io.BytesIO(); im.save(b,'JPEG',quality=88)
    u='data:image/jpeg;base64,'+base64.b64encode(b.getvalue()).decode()
    t=time.time(); r=requests.post(url+'/v1/chat/completions',headers=H,json={'model':model,'reasoning_effort':'none','messages':[{'role':'user','content':[{'type':'text','text':P},{'type':'image_url','image_url':{'url':u}}]}],'max_tokens':400,'temperature':0},timeout=900)
    dt=time.time()-t; j=r.json(); us=j.get('usage',{}); times.append(dt)
    print(label,Path(p).name[:10],r.status_code,round(dt,2),'s prompt',us.get('prompt_tokens'),'gen',us.get('completion_tokens'),'|',j['choices'][0]['message']['content'][:140].replace('\n',' '),flush=True)
print(label,'median new-frame s',round(sorted(times)[len(times)//2],2))
