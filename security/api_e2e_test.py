"""End-to-end: upload a clip as tech, wait for processing, check auth on footage,
no-overwrite on re-upload, and a natural-language query. Arg 1: path to a video.

Run against a DEV server on a scratch DB (it logs in with the built-in dev
passwords and writes data):

    SENTINEL_DB_PATH=/tmp/scratch.db DISABLE_AI_ENGINE=1 \
        python -m uvicorn backend.server:app --host 127.0.0.1 --port 8765
    SENTINEL_URL=http://127.0.0.1:8765 python security/api_e2e_test.py
"""
import os
import requests, time
B=os.environ.get("SENTINEL_URL", "http://127.0.0.1:8765"); S=requests.Session(); S.trust_env=False
t=S.post(B+"/api/login",json={"username":"techteam","password":"tech@sentinel"}).json()["token"]
H={"Authorization":f"Bearer {t}"}
import sys
src = sys.argv[1] if len(sys.argv) > 1 else "data/urfall/rgb/fall-09-cam0.mp4"
r=S.post(B+"/api/upload",headers=H,files={"file":("e2e_fall09.mp4",open(src,"rb"),"video/mp4")}).json(); print("upload:",r)
t0=time.time()
while time.time()-t0<300:
    st=S.get(B+"/api/status",headers=H,params={"video_path":r["db_video_path"]}).json()
    if st.get("status")!="processing": break
    time.sleep(3)
print("status:",st,"after",round(time.time()-t0,1),"s")
for u in (r["video_url"],r["output_url"]):
    a=S.get(B+u); b=S.get(B+u,params={"token":t}); print(u,"anon",a.status_code,"auth",b.status_code,len(b.content),"bytes")
ev=S.get(B+"/api/events",headers=H).json(); print("events:",type(ev).__name__, (len(ev) if isinstance(ev,list) else list(ev)[:5]))
al=S.get(B+"/api/alerts",headers=H).json(); print("alerts:", al if isinstance(al,dict) and len(str(al))<300 else (len(al) if isinstance(al,list) else str(al)[:300]))
r2=S.post(B+"/api/upload",headers=H,files={"file":("e2e_fall09.mp4",open(src,"rb"),"video/mp4")}).json(); print("same-name re-upload ->",r2["filename"])
q=S.post(B+"/api/query",headers=H,json={"query":"show people in camera 1"}); print("NL query:",q.status_code,str(q.json())[:200])
