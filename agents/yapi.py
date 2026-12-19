import json, urllib.parse, urllib.request
from pathlib import Path
Y = Path(__file__).resolve().parent.parent
URL = "http://127.0.0.1:8840"
class _NoRedir(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*a,**k): return None
def cookie():
    code=(Y/"var/access_code.txt").read_text().strip()
    try: r=urllib.request.build_opener(_NoRedir).open(urllib.request.Request(URL+"/login",data=urllib.parse.urlencode({"code":code}).encode()))
    except urllib.error.HTTPError as e: r=e
    return r.headers.get("Set-Cookie","").split(";")[0]
def call(ck,path,body=None):
    h={"Cookie":ck}
    if body is not None: h["Content-Type"]="application/json"
    req=urllib.request.Request(URL+path,data=None if body is None else json.dumps(body).encode(),headers=h)
    return json.load(urllib.request.urlopen(req))
