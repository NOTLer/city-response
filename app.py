"""Учебная микросервисная система City Response без внешних Python-зависимостей."""
import json, os, sqlite3, sys, threading, time, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROLE = os.getenv("ROLE", "gateway")
PORT = int(os.getenv("PORT", "8080"))
DATA = os.getenv("DATA_DIR", "/data")
BROKER = os.getenv("BROKER_URL", "http://broker:9000")
SERVICES = {"incident": "http://incident-service:8080", "resource": "http://resource-service:8080", "dispatch": "http://dispatch-service:8080", "operation": "http://operation-service:8080", "notification": "http://notification-service:8080"}
EVENT_TARGETS = {
    "operation.accepted": ["dispatch"],
    "operation.rejected": ["dispatch"],
    "operation.completed": ["dispatch"],
    "dispatch.confirmed": ["operation", "notification"],
    "dispatch.cancelled": ["notification"],
    "dispatch.completed": ["incident", "notification"],
}

def event_targets(kind): return EVENT_TARGETS.get(kind, [])

def now(): return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
def audit(message): print(f"[{ROLE.upper()}] {message}", flush=True)
def db():
    os.makedirs(DATA, exist_ok=True)
    c = sqlite3.connect(os.path.join(DATA, ROLE + ".sqlite"))
    c.row_factory = sqlite3.Row
    c.execute("create table if not exists records (id text primary key, body text not null)")
    c.execute("create table if not exists idem (k text primary key, body text not null)")
    c.execute("create table if not exists inbox (id text primary key)")
    return c
LOCAL = threading.local()
def conn():
    if not hasattr(LOCAL, "connection"): LOCAL.connection = db()
    return LOCAL.connection
def put(x):
    conn().execute("insert or replace into records values (?,?)", (x["id"], json.dumps(x)))
    conn().commit()
def get(i):
    r = conn().execute("select body from records where id=?", (i,)).fetchone()
    return json.loads(r[0]) if r else None
def all_records(): return [json.loads(x[0]) for x in conn().execute("select body from records")]
def problem(h, code, detail):
    h.reply(code, {"type": "https://city-response.local/problems/"+str(code), "title": "Ошибка запроса", "status": code, "detail": detail, "instance": h.path, "traceId": str(uuid.uuid4())}, "application/problem+json")
def request(url, method="GET", body=None, headers=None):
    data = json.dumps(body).encode() if body is not None else None
    req = Request(url, data=data, method=method, headers={"Content-Type":"application/json", **(headers or {})})
    try:
        with urlopen(req, timeout=4) as r: return r.status, json.loads(r.read() or b"{}")
    except HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")
    except URLError:
        # Зависимый контейнер ещё запускается или временно недоступен.
        return 503, {"type":"https://city-response.local/problems/503", "title":"Сервис временно недоступен", "status":503, "detail":"Не удалось соединиться с зависимым сервисом"}
def event(kind, payload):
    payload = {"eventId":str(uuid.uuid4()), "schemaVersion":1, "occurredAt":now(), **payload}
    audit(f"EVENT OUT | {kind} | eventId={payload['eventId']} | dispatchId={payload.get('dispatchId', '-')}")
    request(BROKER+"/publish", "POST", {"type":kind, "payload":payload})
def service_url(name, path): return SERVICES[name]+path

class H(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args): print("%s %s" % (ROLE, fmt % args), flush=True)
    def body(self):
        try: return json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        except json.JSONDecodeError: return None
    def reply(self, code, obj=None, typ="application/json"):
        raw = json.dumps(obj, ensure_ascii=False).encode() if obj is not None else b""
        self.send_response(code); self.send_header("Content-Type", typ); self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)
    def raw(self, code, raw, typ):
        self.send_response(code); self.send_header("Content-Type", typ); self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)
    def do_GET(self): route(self, "GET")
    def do_POST(self): route(self, "POST")

def idempotent(h, payload):
    key = h.headers.get("Idempotency-Key")
    if not key: problem(h, 400, "Требуется заголовок Idempotency-Key"); return None
    old = conn().execute("select body from idem where k=?", (ROLE+key,)).fetchone()
    if old: return json.loads(old[0])
    return False
def remember(h, data):
    conn().execute("insert or replace into idem values (?,?)", (ROLE+h.headers["Idempotency-Key"], json.dumps(data))); conn().commit()

def broker(h, method):
    if h.path == "/health": return h.reply(200, {"status":"UP"})
    if h.path != "/publish" or method != "POST": return problem(h,404,"Маршрут не найден")
    msg=h.body(); kind=msg["type"]; targets=event_targets(kind)
    audit(f"EVENT RECEIVED | {kind} | eventId={msg['payload']['eventId']} | recipients={','.join(targets) or 'none'}")
    for target in targets:
        def deliver(recipient=target):
            audit(f"EVENT SEND | {kind} -> {recipient}-service")
            code, _ = request(service_url(recipient,"/events"),"POST",msg)
            audit(f"EVENT DELIVERY | {kind} -> {recipient}-service | HTTP {code}")
        threading.Thread(target=deliver, daemon=True).start()
    h.reply(202,{"accepted":True,"subscribers":targets})

def gateway(h, method):
    if h.path == "/" and method == "GET":
        with open("ui.html", "rb") as page: return h.raw(200, page.read(), "text/html; charset=utf-8")
    if h.path == "/health": return h.reply(200,{"status":"UP","service":"api-gateway"})
    paths={"incidents":"incident","teams":"resource","dispatches":"dispatch","operations":"operation","notifications":"notification","notification-preferences":"notification"}
    part=h.path.split("/")[3] if len(h.path.split("/"))>3 else ""
    if part not in paths: return problem(h,404,"Gateway публикует только /api/v1")
    b=h.body() if method=="POST" else None
    code,data=request(service_url(paths[part],h.path),method,b,{k:v for k,v in h.headers.items() if k.lower() in ("idempotency-key","x-demo-fail-operation")})
    h.reply(code,data,"application/problem+json" if code>=400 else "application/json")

def receive_event(h):
    msg=h.body(); p=msg["payload"]; eid=p["eventId"]
    if conn().execute("select 1 from inbox where id=?",(eid,)).fetchone():
        audit(f"EVENT SKIPPED | {msg['type']} | eventId={eid} | duplicate")
        return h.reply(200,{"duplicate":True})
    audit(f"EVENT IN | {msg['type']} | eventId={eid} | dispatchId={p.get('dispatchId', '-')}")
    conn().execute("insert into inbox values (?)",(eid,)); conn().commit()
    did=p.get("dispatchId")
    if ROLE=="dispatch":
        d=get(did)
        if d and msg["type"]=="operation.accepted":
            d["status"]="CONFIRMED"; d["version"]+=1; put(d)
            request(service_url("resource",f"/internal/v1/reservations/{did}/confirm"),"POST",{}, {"Idempotency-Key":str(uuid.uuid4())})
            event("dispatch.confirmed",{"dispatchId":did,"incidentId":d["incidentId"],"teamId":d["teamId"]})
        elif d and msg["type"]=="operation.rejected": compensate(d,"Бригада отклонила предложение")
        elif d and msg["type"]=="operation.completed":
            d["status"]="COMPLETED"; d["version"]+=1; put(d); request(service_url("resource",f"/internal/v1/reservations/{did}/release"),"POST",{}, {"Idempotency-Key":str(uuid.uuid4())}); event("dispatch.completed",{"dispatchId":did,"incidentId":d["incidentId"],"teamId":d["teamId"]})
    elif ROLE=="operation" and msg["type"]=="dispatch.confirmed":
        o=get(did)
        if o and o["status"]=="ACCEPTED": o["status"]="ACTIVE"; put(o)
    elif ROLE=="incident" and msg["type"]=="dispatch.completed":
        i=get(p["incidentId"])
        if i: i["status"]="CLOSED"; put(i)
    elif ROLE=="notification":
        n={"id":str(uuid.uuid4()),"event":msg["type"],"dispatchId":did,"status":"SENT","createdAt":now()}; put(n)
    audit(f"EVENT PROCESSED | {msg['type']} | eventId={eid}")
    h.reply(200,{"received":True})

def compensate(d, reason):
    did=d["id"]; d["status"]="CANCELLED"; d["reason"]=reason; d["version"]+=1; put(d)
    request(service_url("operation",f"/internal/v1/operations/{did}/cancel"),"POST",{}, {"Idempotency-Key":str(uuid.uuid4())})
    request(service_url("resource",f"/internal/v1/reservations/{did}/release"),"POST",{}, {"Idempotency-Key":str(uuid.uuid4())})
    event("dispatch.cancelled",{"dispatchId":did,"incidentId":d["incidentId"],"teamId":d["teamId"],"reason":reason})

def business(h, method):
    if h.path=="/health": return h.reply(200,{"status":"UP","service":ROLE})
    if h.path=="/events" and method=="POST": return receive_event(h)
    p=h.path; b=h.body() if method=="POST" else {}
    # Incident service
    if ROLE=="incident" and p=="/api/v1/incidents" and method=="POST":
        old=idempotent(h,b)
        if old is None:return
        if old is not False:return h.reply(201,old)
        if not b or not all(k in b for k in ("kind","address","priority")):return problem(h,400,"Нужны kind, address, priority")
        x={"id":str(uuid.uuid4()),"kind":b["kind"],"address":b["address"],"description":b.get("description",""),"priority":b["priority"],"status":"OPEN","createdAt":now()};put(x);remember(h,x);event("incident.created",{"incidentId":x["id"]});return h.reply(201,x)
    if ROLE=="incident" and p.startswith("/api/v1/incidents/") and method=="GET":
        x=get(p.rsplit("/",1)[1]); return h.reply(200,x) if x else problem(h,404,"Происшествие не найдено")
    if ROLE=="incident" and p=="/api/v1/incidents" and method=="GET": return h.reply(200,{"items":all_records(),"total":len(all_records())})
    # Resource service
    if ROLE=="resource" and p=="/api/v1/teams" and method=="POST":
        old=idempotent(h,b)
        if old is None:return
        if old is not False:return h.reply(201,old)
        if not b or not b.get("name") or b.get("capability") not in ("GAS","WATER","RESCUE"):return problem(h,400,"Нужны name и capability GAS/WATER/RESCUE")
        x={"id":str(uuid.uuid4()),"name":b["name"],"capability":b["capability"],"status":"AVAILABLE","createdAt":now()};put(x);remember(h,x);return h.reply(201,x)
    if ROLE=="resource" and p=="/api/v1/teams" and method=="GET":
        xs=[x for x in all_records() if "capability" in x];return h.reply(200,{"items":xs,"total":len(xs)})
    if ROLE=="resource" and p=="/internal/v1/reservations" and method=="POST":
        did,tid=b.get("dispatchId"),b.get("teamId"); team=get(tid)
        if not team:return problem(h,404,"Бригада не найдена")
        if team["status"]!="AVAILABLE":return problem(h,409,"Бригада уже зарезервирована")
        team["status"]="HELD";put(team); x={"id":"reservation:"+did,"dispatchId":did,"teamId":tid,"status":"HELD","createdAt":now()};put(x);return h.reply(201,x)
    if ROLE=="resource" and p.startswith("/internal/v1/reservations/") and method=="POST":
        did=p.split("/")[4]; x=get("reservation:"+did)
        if not x:return problem(h,404,"Резерв не найден")
        if p.endswith("/confirm"):x["status"]="CONFIRMED"
        if p.endswith("/release"):x["status"]="RELEASED";t=get(x["teamId"]);t["status"]="AVAILABLE";put(t)
        put(x);return h.reply(200,x)
    # Dispatch service
    if ROLE=="dispatch" and p=="/api/v1/dispatches" and method=="POST":
        old=idempotent(h,b)
        if old is None:return
        if old is not False:return h.reply(202,old)
        if not b or not b.get("incidentId") or not b.get("teamId"):return problem(h,400,"Нужны incidentId и teamId")
        did=str(uuid.uuid4()); d={"id":did,"incidentId":b["incidentId"],"teamId":b["teamId"],"status":"PREPARING","acceptBy":now(),"version":1};put(d)
        audit(f"SAGA START | dispatchId={did} | reserve teamId={d['teamId']}")
        c,_=request(service_url("resource","/internal/v1/reservations"),"POST",{"dispatchId":did,"teamId":d["teamId"]},{"Idempotency-Key":str(uuid.uuid4())})
        if c>=400: d["status"]="CANCELLED";put(d);remember(h,d);return h.reply(202,d)
        headers={"Idempotency-Key":str(uuid.uuid4())}
        if h.headers.get("X-Demo-Fail-Operation"):headers["X-Demo-Fail-Operation"]="true"
        c,_=request(service_url("operation",f"/internal/v1/operations/{did}"),"POST",{"teamId":d["teamId"]},headers)
        if c>=500: compensate(d,"operation-service недоступен (демонстрационный сбой)")
        else: d["status"]="OFFERED";put(d);audit(f"SAGA OFFERED | dispatchId={did} | operation-service accepted proposal")
        remember(h,d);return h.reply(202,d)
    if ROLE=="dispatch" and p.startswith("/api/v1/dispatches/") and method=="GET":
        x=get(p.rsplit("/",1)[1]);return h.reply(200,x) if x else problem(h,404,"Назначение не найдено")
    if ROLE=="dispatch" and p=="/api/v1/dispatches" and method=="GET":return h.reply(200,{"items":all_records(),"total":len(all_records())})
    # Operation service
    if ROLE=="operation" and p.startswith("/internal/v1/operations/") and method=="POST" and not p.endswith("/cancel"):
        if h.headers.get("X-Demo-Fail-Operation"): return problem(h,503,"operation-service искусственно недоступен")
        did=p.rsplit("/",1)[1];x={"id":did,"dispatchId":did,"teamId":b["teamId"],"status":"OFFERED","createdAt":now()};put(x);return h.reply(201,x)
    if ROLE=="operation" and p.endswith("/cancel") and method=="POST":
        did=p.split("/")[4];x=get(did)
        if x:x["status"]="CANCELLED";put(x)
        return h.reply(200,x or {})
    if ROLE=="operation" and "/decision" in p and method=="POST":
        did=p.split("/")[4];x=get(did)
        if not x:return problem(h,404,"Задание не найдено")
        if x["status"]!="OFFERED":return problem(h,409,"Решение уже принято")
        if b.get("decision") not in ("ACCEPT","REJECT"):return problem(h,400,"decision: ACCEPT или REJECT")
        x["status"]="ACCEPTED" if b["decision"]=="ACCEPT" else "CANCELLED";put(x);event("operation.accepted" if b["decision"]=="ACCEPT" else "operation.rejected",{"dispatchId":did,"teamId":x["teamId"]});return h.reply(200,x)
    if ROLE=="operation" and "/reports" in p and method=="POST":
        did=p.split("/")[4];x=get(did)
        if not x:return problem(h,404,"Задание не найдено")
        typ=b.get("type")
        if typ=="ARRIVED" and x["status"]=="ACTIVE":x["status"]="ON_SITE"
        elif typ=="COMPLETED" and x["status"] in ("ACTIVE","ON_SITE"):x["status"]="COMPLETED";event("operation.completed",{"dispatchId":did,"teamId":x["teamId"]})
        else:return problem(h,409,"Некорректный переход состояния")
        put(x);return h.reply(200,x)
    if ROLE=="operation" and p.startswith("/api/v1/operations/") and method=="GET":
        x=get(p.split("/")[4]);return h.reply(200,x) if x else problem(h,404,"Задание не найдено")
    if ROLE=="notification" and p=="/api/v1/notifications" and method=="GET":return h.reply(200,{"items":all_records(),"total":len(all_records())})
    return problem(h,404,"Маршрут не найден")

def route(h, method):
    if ROLE=="broker": return broker(h,method)
    if ROLE=="gateway": return gateway(h,method)
    return business(h,method)
if __name__=="__main__":
    print(f"{ROLE} listening on {PORT}",flush=True);ThreadingHTTPServer(("0.0.0.0",PORT),H).serve_forever()
