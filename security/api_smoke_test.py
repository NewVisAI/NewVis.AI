"""Feature smoke test: every GET route as developer and principal; reports any 5xx.

Run against a DEV server on a scratch DB (it logs in with the built-in dev
passwords and writes data):

    SENTINEL_DB_PATH=/tmp/scratch.db DISABLE_AI_ENGINE=1 \
        python -m uvicorn backend.server:app --host 127.0.0.1 --port 8765
    SENTINEL_URL=http://127.0.0.1:8765 python security/api_smoke_test.py
"""
import os
import re, requests, json
B=os.environ.get("SENTINEL_URL", "http://127.0.0.1:8765"); S=requests.Session(); S.trust_env=False
def tok(u,p): return S.post(B+"/api/login",json={"username":u,"password":p}).json()["token"]
toks={"developer":tok("developer","dev@sentinel"),"principal":tok("principal","principal@sentinel")}
spec=S.get(B+"/openapi.json").json(); res=[]
for path,ops in spec["paths"].items():
    if "get" not in ops or "{" in path and not re.search(r"\{(camera_id|alert_id|zone_id|gid|global_id)\}",path): pass
    if "get" not in ops: continue
    url=B+re.sub(r"\{[^}]+\}","1",path)
    for role,t in toks.items():
        try: r=S.get(url,headers={"Authorization":f"Bearer {t}"},params={"token":t},timeout=30,stream=True); code=r.status_code; body=r.raw.read(300).decode('utf-8','replace'); r.close()
        except Exception as e: code,body="EXC",str(e)[:100]
        res.append((code,role,path,body[:140].replace("\n"," ")))
for c,role,p,b in sorted(res,key=lambda x:str(x[0])):
    if str(c).startswith("5") or c=="EXC": print("ERROR",c,role,p,b)
from collections import Counter; print(Counter(str(c) for c,_,_,_ in res))
