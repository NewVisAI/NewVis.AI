"""Black-box API security test: every route from /openapi.json without login and as the
view-only principal role, path traversal, lockout, upload abuse, headers, CORS, rate limits.

Run against a DEV server on a scratch DB (it logs in with the built-in dev
passwords and writes data):

    SENTINEL_DB_PATH=/tmp/scratch.db DISABLE_AI_ENGINE=1 \
        python -m uvicorn backend.server:app --host 127.0.0.1 --port 8765
    SENTINEL_URL=http://127.0.0.1:8765 python security/api_attack_test.py
"""
import os
import json, re, sys, requests, asyncio
B=os.environ.get("SENTINEL_URL", "http://127.0.0.1:8765")
S=requests.Session(); S.trust_env=False
out={"findings":[],"routes":[]}
def find(sev, title, detail): out["findings"].append({"severity":sev,"title":title,"detail":detail}); print(f"[{sev}] {title} :: {detail}")
def tok(u,p):
    r=S.post(B+"/api/login",json={"username":u,"password":p}); return r.json().get("token") if r.ok else None
spec=S.get(B+"/openapi.json")
if spec.ok: find("LOW","OpenAPI schema + /docs exposed without login", "/openapi.json and /docs list every endpoint to anonymous users")
spec=spec.json()
dev=tok("developer","dev@sentinel"); pr=tok("principal","principal@sentinel"); te=tok("techteam","tech@sentinel")
print("tokens:", bool(dev), bool(pr), bool(te))
PUBLIC={("post","/api/login"),("get","/"),("get","/app"),("post","/api/leads"),("get","/api/license/status"),("get","/landing")}
# routes that self-check ?token= in the handler
for path,ops in spec["paths"].items():
    for meth,op in ops.items():
        url=B+re.sub(r"\{[^}]+\}","1",path)
        r=S.request(meth,url,timeout=20,json={} if meth in("post","put","patch") else None)
        out["routes"].append({"method":meth.upper(),"path":path,"anon_status":r.status_code})
        if (meth,path) not in PUBLIC and r.status_code not in (401,403):
            find("HIGH" if r.status_code<300 else "INFO","Endpoint reachable without login" if r.status_code<300 else "Unauthenticated request not rejected with 401",f"{meth.upper()} {path} -> {r.status_code} {r.text[:120]!r}")
# role escalation: principal calling non-GET endpoints
for path,ops in spec["paths"].items():
    for meth in ops:
        if meth=="get" or (meth,path) in PUBLIC or path in("/api/logout",): continue
        url=B+re.sub(r"\{[^}]+\}","1",path)
        r=S.request(meth,url,headers={"Authorization":f"Bearer {pr}"},json={},timeout=30)
        if r.status_code<300 or r.status_code==422:
            # 422 = passed auth, failed validation -> principal is allowed by role
            find("MEDIUM" if r.status_code==422 else "HIGH","Principal (view-only role) passes auth on a write endpoint",f"{meth.upper()} {path} -> {r.status_code}")
# targeted
for p in ["/static/uploads/x.mp4","/static/../backend/auth.py","/static/%2e%2e/%2e%2e/backend/auth.py","/static/..%2f..%2fbackend%2fauth.py"]:
    r=S.get(B+p); print("anon",p,r.status_code)
    if r.status_code==200: find("HIGH","Static file served without login",p)
for p in ["/static/%2e%2e/%2e%2e/backend/auth.py","/static/..%2f..%2fbackend%2fauth.py","/static/../../../../etc/passwd"]:
    r=S.get(B+p,params={"token":dev}); print("auth",p,r.status_code)
    if r.status_code==200: find("HIGH","Path traversal out of static/",p)
for p in ["/etc/passwd","backend/auth.py","../cctv_logs.db"]:
    r=S.get(B+"/api/clip/video",params={"path":p,"token":dev}); print("clip",p,r.status_code)
    if r.status_code==200: find("HIGH","/api/clip/video serves arbitrary file",p)
# lockout over HTTP
for i in range(6): S.post(B+"/api/login",json={"username":"techteam","password":"x"})
r=S.post(B+"/api/login",json={"username":"techteam","password":"tech@sentinel"})
print("lockout check (expect refusal):",r.status_code)
if r.ok: find("HIGH","Login lockout not enforced over HTTP","6 bad + good password accepted")
# uploads
files={"file":("..",b"x","video/mp4")}
r=S.post(B+"/api/upload",headers={"Authorization":f"Bearer {dev}"},files=files); print("upload '..':",r.status_code,r.text[:80])
r=S.post(B+"/api/upload",headers={"Authorization":f"Bearer {dev}"},files={"file":("evil.php",b"<?php",'text/plain')}); print("upload .php:",r.status_code)
# headers
h=S.get(B+"/api/cameras",headers={"Authorization":f"Bearer {dev}"}).headers
for k in ["X-Content-Type-Options","X-Frame-Options","Referrer-Policy","Cache-Control"]:
    if k not in h: find("LOW","Missing security header",k)
print("CORS:",S.options(B+"/api/cameras",headers={"Origin":"https://evil.example","Access-Control-Request-Method":"GET"}).headers.get("access-control-allow-origin"))
# leads spam
codes=[S.post(B+"/api/leads",json={"name":"a","email":"a@b.co","phone":"1"}).status_code for _ in range(30)]
if codes.count(200)==30: find("LOW","/api/leads has no rate limit","30/30 anonymous lead submissions accepted in a burst")
# ws
async def ws():
    import websockets
    try:
        async with websockets.connect("ws://127.0.0.1:8765/ws/alerts?token=bad", proxy=None) as w:
            await w.recv()
    except Exception as e: return str(e)[:80]
print("ws bad token:",asyncio.run(ws()))
json.dump(out,open("api_attack_report.json","w"),indent=1)
print("routes probed:",len(out["routes"]),"findings:",len(out["findings"]))
