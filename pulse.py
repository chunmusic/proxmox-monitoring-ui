"""PVE Pulse. Fixed-target, read-only collector and HTTPS dashboard."""
import telegram_notify
import math, hashlib, hmac, http.client, json, os, re, ipaddress, shutil, socket
import sqlite3, ssl, time
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from contextlib import contextmanager, closing


os.umask(0o077)
ROOT = Path(__file__).resolve().parent
CFG = Path(os.getenv("PULSE_CONFIG", Path.home()/".config/pve-pulse"))
BIND = os.getenv("PULSE_BIND", "192.0.2.10")
PVE = "192.0.2.20"
NODE = "pve1"
PIN = os.getenv("PVE_CERT_SHA256", "").replace(":", "").lower()
DB = CFG/"history.db"
PUBLIC = ROOT/"public"
snapshot = {}
prev = None
last_error = None
LAN = ipaddress.ip_network("192.0.2.0/24")
def allowed(peer, headers):
    # Trust only direct clients on dashboard's LAN.
    return (ipaddress.ip_address(peer) in LAN
            and headers.get("Host","").lower() in {"192.0.2.10:3443","dashboard:3443","dashboard.example.org:3443"}
            and not any(h in headers for h in ("Forwarded","X-Forwarded-For","X-Real-IP")))
class Problem(Exception): pass

def api(path, token=""):
    # Verify the saved leaf certificate fingerprint before sending credentials.
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    conn = http.client.HTTPSConnection(PVE,8006,context=ctx,timeout=5)
    try:
        conn.connect()
        if not hmac.compare_digest(hashlib.sha256(conn.sock.getpeercert(True)).hexdigest(),PIN):
            raise Problem("Certificate changed. Verify the Proxmox fingerprint.")
        headers = {"Authorization":"PVEAPIToken="+token} if token else {}
        conn.request("GET","/api2/json/"+path,headers=headers)
        r=conn.getresponse()
        if r.status!=200:
            if r.status==401 and not token: raise Problem("Proxmox reachable · API token needed (401)")
            raise Problem("Proxmox API returned HTTP "+str(r.status))
        return json.loads(r.read())["data"]
    finally:
        conn.close()

def pct(n,d):
    if n is not None and d: return round(n*100/d,2)

def local():
    global prev
    t=time.monotonic()
    usage=int(Path("/sys/fs/cgroup/cpu.stat").read_text().split()[1])
    cores=len(os.sched_getaffinity(0))
    mem={line.split(':')[0]:int(line.split()[1])*1024 for line in Path('/proc/meminfo').read_text().splitlines()}
    net=[line.split(':')[1].split() for line in Path('/proc/net/dev').read_text().splitlines()[2:] if 'lo:' not in line]
    rx,tx=[sum(int(row[i]) for row in net) for i in (0,8)]
    load=rin=rout=None
    if prev:
        dt=t-prev[0]
        load=pct(max(0,usage-prev[1]),dt*1e6*cores)
        rin,rout=[round(max(0,v-old)*8/1e6/dt,4) for v,old in zip((rx,tx),prev[2:])]
    prev=t,usage,rx,tx
    disk=shutil.disk_usage("/")
    g=dict(key="local",name=socket.gethostname(),type="LXC",id="local",status="running",
           cpu=load,mem=pct(mem['MemTotal']-mem['MemAvailable'],mem['MemTotal']),
           cores=len(os.sched_getaffinity(0)),ram=mem['MemTotal'],disk=disk.total,
           uptime=int(float(Path('/proc/uptime').read_text().split()[0])),rx=rin,tx=rout)
    return [g],[dict(name="Local filesystem",used=disk.used,total=disk.total,available=disk.free,active=1)]

def inventory(rows):
    machines=[]; disks=[]
    for r in rows:
        if r.get('node')!=NODE or r.get("template"):continue
        kind=r.get('type')
        if kind=='storage':
            disks.append(dict(name=r['storage'],used=r.get('disk'),total=r.get('maxdisk')))
        if kind not in ('qemu','lxc','node'):continue
        host=kind=='node'
        machines.append(dict(key=r['id'],name=NODE if host else r.get('name') or str(r['vmid']),
          type={'node':'Host','qemu':'VM','lxc':'LXC'}[kind],id=NODE if host else r['vmid'],
          status=r.get('status','unknown'),cpu=pct(r.get('cpu'),1),mem=pct(r.get('mem'),r.get('maxmem')),
          ram=r.get('maxmem'),cores=r.get('maxcpu'),disk=r.get('maxdisk'),uptime=r.get('uptime')))
    if not any(g['type']=='Host' for g in machines):
        raise Problem("No visible pve1 node. Check token permissions.")
    return sorted(machines,key=lambda g:(g['type']=='Host',str(g['id']))),disks

def task_events(rows):
    events = []
    for r in rows:
        if r.get("node", NODE) != NODE:
            continue
        start = int(r["starttime"])
        end = int(r["endtime"]) if r.get("endtime") else None
        result = r.get("status")
        events.append(dict(ts=end or start, id=str(r.get("id") or NODE),
            title=str(r["type"]), detail=str(result or "In progress")[:220],
            level="ok" if result == "OK" else "error" if result else "info",
            backup=r["type"] == "vzdump", start=start, end=end,
            kind="console" if r["type"] in ("vncproxy", "vncshell", "spiceproxy", "termproxy") else "task"))
    return events


def record_activity(db, ts, machines, rows):
    guests = {str(g["id"]): g for g in machines if g["type"] in ("VM", "LXC") and g["key"] != "local"}
    cutoff = ts - 31 * 86400

    def save(key, uid, event):
        db.execute("""INSERT INTO guest_events(k,uid,ts,payload) VALUES(?,?,?,?)
            ON CONFLICT(k,uid) DO UPDATE SET ts=excluded.ts,payload=excluded.payload
            WHERE guest_events.payload != excluded.payload""",
            (key, uid, event["ts"], json.dumps(event)))

    for row in rows:
        guest = guests.get(str(row.get("id")))
        if not guest or row.get("node", NODE) != NODE:
            continue
        task = row["type"]
        if (task.startswith("qm") and guest["type"] != "VM") or (
                task.startswith("vz") and task != "vzdump" and guest["type"] != "LXC"):
            continue
        event = task_events([row])[0]
        if event["ts"] < cutoff:
            continue
        # UPIDs can contain usernames. Keep only a stable digest for deduplication.
        identity = row.get("upid") or json.dumps([task, event["start"], row.get("pid")])
        save(guest["key"], hashlib.sha256(identity.encode()).hexdigest(), event)

    for guest in guests.values():
        key = guest["key"]
        old = db.execute("SELECT ts,status,uptime FROM guest_last WHERE k=?", (key,)).fetchone()
        status, uptime = guest["status"], guest.get("uptime")
        title = None
        if not old:
            title = "First observation"
        elif ts - old[0] > 90:
            title = "Monitoring resumed"
        elif status != old[1]:
            title = f"{old[1].capitalize()} → {status}"
        elif status == "running" and old[2] is not None and uptime is not None and uptime < old[2]:
            title = "Uptime reset"
        if title:
            save(key, f"sample-{ts}", dict(ts=ts, id=str(guest["id"]), kind="observation",
                title=title, detail=status, level="info", cpu=guest.get("cpu"),
                mem=guest.get("mem"), uptime=uptime, previous=old[0] if old else None))
        db.execute("INSERT OR REPLACE INTO guest_last VALUES(?,?,?,?)", (key, ts, status, uptime))
    db.execute("DELETE FROM guest_events WHERE ts < ?", (cutoff,))
    db.execute("DELETE FROM guest_last WHERE ts < ?", (cutoff,))


def guest_activity(key, hours):
    current = snapshot
    if not any(g["key"] == key and g["type"] in ("VM", "LXC") and key != "local"
               for g in current.get("machines", [])):
        return None
    end = current["ts"]
    with database() as db:
        rows = db.execute("""SELECT payload FROM guest_events WHERE k=? AND ts BETWEEN ? AND ?
            ORDER BY ts DESC, rowid DESC LIMIT 501""", (key, end - hours * 3600, end)).fetchall()
    return {"events": [json.loads(row[0]) for row in rows[:500]], "limited": len(rows) > 500}


@contextmanager
def database():
    with closing(sqlite3.connect(DB,timeout=8)) as db, db:
        yield db
def init():
    with database() as db:
        db.executescript(telegram_notify.SCHEMA+"""PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS samples(ts INTEGER,k TEXT,up INTEGER,cpu REAL,mem REAL,rx REAL,tx REAL,PRIMARY KEY(k,ts));
        CREATE INDEX IF NOT EXISTS times ON samples(ts);
        CREATE TABLE IF NOT EXISTS active_alerts(k TEXT PRIMARY KEY,payload TEXT);
        CREATE TABLE IF NOT EXISTS alert_history(ts INTEGER,name TEXT,action TEXT,severity TEXT,reason TEXT);
        CREATE TABLE IF NOT EXISTS polls(ts INTEGER PRIMARY KEY, ok INTEGER, ms REAL);
        CREATE TABLE IF NOT EXISTS guest_events(k TEXT,uid TEXT,ts INTEGER,payload TEXT,PRIMARY KEY(k,uid));
        CREATE INDEX IF NOT EXISTS guest_time ON guest_events(k,ts);
        CREATE INDEX IF NOT EXISTS guest_expiry ON guest_events(ts);
        CREATE TABLE IF NOT EXISTS guest_last(k TEXT PRIMARY KEY,ts INTEGER,status TEXT,uptime INTEGER);
        CREATE TABLE IF NOT EXISTS journal(ts INTEGER,detail TEXT);
        """)
def capacity_issues(disks):
    issues=[]
    for disk in disks:
        usage=pct(disk.get('used'),disk.get('total'))
        if disk.get('active')==0:
            reason="Storage inactive"
        elif disk.get('available')==0:
            reason="No available space"
        elif usage is not None and usage>=90:
            reason="High storage usage"
        else:
            continue
        issues.append(dict(name=disk['name'],reason=reason,usage=usage,
            severity='critical' if reason!="High storage usage" or usage>=95 else 'warning'))
    return sorted(issues,key=lambda x:x['severity'])

def record_alerts(db,ts,disks,error,warnings):
    """Reconcile observations, keeping unresolved conditions across telemetry gaps."""
    previous={k:json.loads(v) for k,v in db.execute('SELECT k,payload FROM active_alerts')}
    current={}
    for issue in capacity_issues(disks):
        current['disk:'+issue['name']]=issue
    complete={d['name'] for d in disks if d.get('available') is not None
              and d.get('active')==1 and d.get('total') and d.get('used') is not None}
    for key,old in previous.items():
        if key.startswith('disk:') and old['name'] not in complete:
            if key not in current or (old['severity']=='critical' and current[key]['severity']=='warning'):
                current[key]=dict(old,unverified=True)
        if error and key.startswith('check:'):
            current[key]=dict(old,unverified=True)
    if error:
        current['api']=dict(name='Proxmox inventory',severity='critical',reason=error)
    for message in warnings:
        key='check:'+message.split(' · ')[0]
        current[key]=dict(name='Monitoring',severity='critical' if message=='Node offline' else 'warning',reason=message)
    for key,item in current.items():
        old=previous.get(key)
        item['since']=old['since'] if old else ts
        item['last_seen']=old['last_seen'] if item.get('unverified') else ts
    for key in sorted(set(previous)|set(current)):
        old,item=previous.get(key),current.get(key)
        if not item: action='Resolved'
        elif not old: action='Opened'
        elif item.get('unverified') and not old.get('unverified'): action='Verification lost'
        elif old.get('unverified') and not item.get('unverified'): action='Confirmed'
        elif (item['severity'],item['reason'])!=(old['severity'],old['reason']): action='Changed'
        else: continue
        entry=item or old
        telegram_notify.enqueue(db,ts,action,entry)
        db.execute('INSERT INTO alert_history VALUES(?,?,?,?,?)',
                   (ts,entry['name'],action,entry['severity'],entry['reason']))
    db.execute('DELETE FROM active_alerts')
    db.executemany('INSERT INTO active_alerts VALUES(?,?)',[(k,json.dumps(v)) for k,v in current.items()])
    db.execute('DELETE FROM alert_history WHERE ts<?',(ts-31*86400,))
    return sorted([v for k,v in current.items() if k.startswith('disk:')],key=lambda i:i['severity']),[
        v for k,v in current.items() if not k.startswith('disk:')]

def collect():
    global snapshot,last_error
    task_rows = []
    tokenfile=CFG/'token'
    error=''; warnings=[];tasks=[];poll_start=None;poll_ms=None;load1=None
    try:
        token=''
        if tokenfile.exists():
            if tokenfile.stat().st_mode & 0o077:raise Problem("Token file must be private (chmod 600).")
            token=tokenfile.read_text().strip().removeprefix("PVEAPIToken=")
            if not re.fullmatch(r'[^\s!=]+@[^\s!=]+![^\s!=]+=[^\s]+',token):raise Problem("Invalid token file format.")
        if not token:
            api("nodes")
            raise Problem("API token needed")
        poll_start=time.monotonic()
        resources=api("cluster/resources",token)
        poll_ms=round((time.monotonic()-poll_start)*1000,2)
        machines,disks=inventory(resources)
        other_nodes=sum(1 for r in resources if r.get('type')=='node' and r.get('node')!=NODE)
        try:
            rows=api("nodes/pve1/tasks?limit=250",token)
            tasks=task_events(rows)
            task_rows=rows
        except (Problem,OSError,ValueError,http.client.HTTPException) as exc:
            warnings.append("Task log unavailable · "+(str(exc) if isinstance(exc,Problem) else type(exc).__name__))
        host=machines[-1]
        if host['status']!='online':warnings.append('Node offline' if host['status']=='offline' else 'Node status unavailable')
        try:
            details={r['storage']:r for r in api("nodes/pve1/storage",token)}
            for disk in disks:
                info=details.get(disk['name'],{})
                disk.update(available=info.get('avail'),active=info.get('active'))
                if disk['active']!=0 and (disk['active'] is None or disk['available'] is None or not disk['total'] or disk['used'] is None):
                    warnings.append('Incomplete storage readings for '+disk['name'])
            if not disks:warnings.append('No visible storage pools')
        except (Problem,OSError,ValueError,http.client.HTTPException,KeyError):
            warnings.append("Storage availability unavailable")
        try:
            node=api("nodes/pve1/status",token)
            if node:load1=float(node['loadavg'][0])
        except (Problem,OSError,ValueError,http.client.HTTPException,KeyError,IndexError,TypeError):
            warnings.append("Node load unavailable")
        try:
            metrics=api("nodes/pve1/rrddata?timeframe=hour&cf=AVERAGE",token)
            recent=[r for r in metrics if time.time()-300<r.get('time',0)<=time.time() and r.get('netin') is not None and r.get('netout') is not None]
            if recent:
                r=max(recent,key=lambda r:r['time'])
                host.update(rx=r['netin']*8e-6,tx=r['netout']*8e-6)
            else:warnings.append('No recent network samples')
        except (Problem,OSError,ValueError,http.client.HTTPException):
            warnings.append("Network history unavailable")
    except Exception as exc:
        error=str(exc) if isinstance(exc,Problem) else "Proxmox unavailable · "+type(exc).__name__
        machines,disks=local()
        warnings=[]
    ts=int(time.time())
    with database() as db:
        record_activity(db,ts,machines,task_rows)
        observed=disks
        if not error and db.execute("SELECT 1 FROM active_alerts WHERE k='disk:Local filesystem'").fetchone():
            disk=shutil.disk_usage("/")
            observed=disks+[dict(name="Local filesystem",used=disk.used,total=disk.total,available=disk.free,active=1)]
        capacity,checks=record_alerts(db,ts,observed,error,warnings)
        if poll_start is not None:
            db.execute('INSERT OR REPLACE INTO polls VALUES(?,?,?)',(ts,int(not error),poll_ms if not error else None))
        db.execute('DELETE FROM polls WHERE ts<?',(ts-31*86400,))
        if last_error is None:
            row=db.execute("SELECT detail FROM journal ORDER BY ts DESC LIMIT 1").fetchone()
            if row:last_error='' if row[0]=='Authenticated Proxmox inventory received' else row[0]
        if error!=last_error:
            db.execute("INSERT INTO journal VALUES(?,?)",(ts,error or "Authenticated Proxmox inventory received"))
            last_error=error
        for g in machines:
            status=g['status']
            up=1 if status in ('running','online') else 0 if status in ('stopped','offline','paused') else None
            db.execute("INSERT OR REPLACE INTO samples VALUES(?,?,?,?,?,?,?)",(ts,g['key'],up,g['cpu'],g['mem'],g.get('rx'),g.get('tx')))
        db.execute("DELETE FROM samples WHERE ts<?",(ts-31*86400,))
        db.execute("DELETE FROM journal WHERE ts<?",(ts-31*86400,))
        journal=[dict(ts=t,id='collector',title='Collector',detail=d,level='info') for t,d in db.execute("SELECT * FROM journal ORDER BY ts DESC LIMIT 50")]
    snapshot=dict(ts=ts,capacity=capacity,checks=checks,load1=load1,other_nodes=0 if error else other_nodes,error=error,warnings=warnings,machines=machines,disks=disks,
        events=sorted(tasks+journal,key=lambda e:-e['ts']),source="local" if error else "pve")

def guest_metrics(key, hours):
    current = snapshot
    if not any(g['key'] == key for g in current.get('machines', [])):
        return None
    end = current['ts']
    start = end - hours * 3600
    with database() as db:
        first = db.execute("SELECT min(ts) FROM samples WHERE k=? AND ts BETWEEN ? AND ?",
                           (key, start, end)).fetchone()[0]
        if first is None:
            return dict(history=[], bucket_seconds=30, ts=end)
        width = max(30, (end - first) // 480)
        # Keep stopped intervals in the timeline, without treating them as zero usage.
        history = list(db.execute("""
            SELECT max(ts), avg(CASE WHEN up=1 THEN cpu END), avg(CASE WHEN up=1 THEN mem END)
            FROM samples WHERE k=? AND ts BETWEEN ? AND ?
            GROUP BY (ts-?)/? ORDER BY max(ts)
        """, (key, start, end, first, width)))
    return dict(history=history, bucket_seconds=width, ts=end)


def data(hours):
    state=snapshot.copy()
    if not state:return {}
    start=state['ts']-3600*hours
    state['events']=[e for e in state['events'] if e['ts']>=start]
    state['machines']=[g.copy() for g in state['machines']]
    with database() as db:
        state["notifications"]=telegram_notify.status(db)
        state['changes']=[dict(ts=t,id=name,title=action+' · '+severity,detail=reason,
            level='ok' if action=='Resolved' else 'error' if severity=='critical' else 'info')
            for t,name,action,severity,reason in db.execute('SELECT * FROM alert_history WHERE ts BETWEEN ? AND ? ORDER BY ts DESC,rowid DESC LIMIT 100',(start,state['ts']))]
        polls=list(db.execute("SELECT ok,ms FROM polls WHERE ts BETWEEN ? AND ?",(start,state['ts'])))
        timings=sorted(ms for ok,ms in polls if ok and ms is not None)
        state['inventory_polls']=dict(count=len(polls),failed=sum(not ok for ok,_ in polls),
            p95=timings[math.ceil(len(timings)*.95)-1] if timings else None)
        first=db.execute("SELECT min(ts) FROM samples WHERE k=? AND ts>=? AND ts<=?",
            (state['machines'][-1]['key'],start,state['ts'])).fetchone()[0] or start
        width=max(1,(state['ts']-first)//480)
        state['bucket_seconds']=width
        for g in state['machines']:
            bins=list(db.execute("""SELECT min(259,(ts-?)*260/?) AS b,min(up),count(up),sum(up)
                FROM samples WHERE k=? AND ts>=? AND ts<=? GROUP BY b""",
                (start,hours*3600,g['key'],start,state['ts'])))
            g['bins']=[None]*260
            for i,u,n,s in bins:g['bins'][i]=u
            g['samples']=sum(b[2] for b in bins)
            g['coverage']=min(100,pct(g['samples'],hours*120))
            g['availability']=pct(sum(b[3] or 0 for b in bins),g['samples'])
        state['history']=list(db.execute("""SELECT max(ts),avg(cpu),avg(mem),avg(rx),avg(tx) FROM samples
          WHERE k=? AND ts>=? AND ts<=? GROUP BY (ts-?)/? ORDER BY max(ts)""",
          (state['machines'][-1]['key'],start,state['ts'],first,width)))
    return state

class Redirect(BaseHTTPRequestHandler):
    def do_GET(self):
        if ipaddress.ip_address(self.client_address[0]) not in LAN:return self.send_error(403)
        self.send_response(302)
        self.send_header("Location","https://192.0.2.10:3443/")
        self.end_headers()
    def log_message(self,*args):pass
