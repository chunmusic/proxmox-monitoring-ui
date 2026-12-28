"""Private Telegram pairing and an ordered, persistent alert outbox."""
import line_notify
import datetime as dt
import getpass
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import sys
import tempfile
import time

TOKEN = re.compile(r'[0-9]{4,20}:[A-Za-z0-9_-]{25,100}')
SCHEMA = """
CREATE TABLE IF NOT EXISTS line_retry(id INTEGER PRIMARY KEY, started INTEGER);
CREATE TABLE IF NOT EXISTS tg_queue(
 id INTEGER PRIMARY KEY AUTOINCREMENT, destination TEXT NOT NULL,
 message TEXT NOT NULL, attempts INTEGER DEFAULT 0, due INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS tg_state(
 id INTEGER PRIMARY KEY CHECK(id=1), destination TEXT, sent INTEGER, problem TEXT
);
"""

class DeliveryError(Exception):
    def __init__(self, message, wait=0):
        self.wait = wait
        super().__init__(message)

def api(token, method, **payload):
    if not TOKEN.fullmatch(token):
        raise DeliveryError("Invalid Telegram bot token format")
    conn = http.client.HTTPSConnection('api.telegram.org', timeout=16)
    try:
        conn.request('POST', '/bot'+token+'/'+method, json.dumps(payload).encode(),
                     {'Content-Type':'application/json'})
        response = conn.getresponse()
        data = json.loads(response.read())
        if response.status != 200 or not data.get('ok'):
            raise DeliveryError('Telegram HTTP '+str(response.status),
                                int(data.get('parameters',{}).get('retry_after',0)))
        return data['result']
    except (ValueError, KeyError, TypeError, OSError, http.client.HTTPException):
        raise DeliveryError('Telegram connection or response error') from None
    finally:
        conn.close()

def config(folder):
    path=folder/'telegram.json'
    if not path.exists(): return None
    if path.stat().st_mode & 0o077: raise DeliveryError('Private file permissions required')
    try:
        obj=json.loads(path.read_text())
        if TOKEN.fullmatch(obj['token']) and int(obj['chat'])>0 and obj['destination']:
            return obj
    except (OSError,TypeError,KeyError,ValueError):
        pass
    raise DeliveryError('Check Telegram configuration')

def enqueue(db, ts, action, issue):
    dest=db.execute('SELECT destination FROM tg_state WHERE id=1').fetchone()
    if not dest: return
    badge='✅ Recovery' if action=='Resolved' else ('🔴 Critical' if issue['severity']=='critical' else '🟠 Warning')
    when=dt.datetime.fromtimestamp(ts,dt.timezone(dt.timedelta(hours=7))).strftime('%Y-%m-%d %H:%M ICT')
    detail=issue['reason']
    if action=='Resolved':
        detail='Cleared · '+detail
    elif issue.get('usage') is not None:
        detail+=f" · {issue['usage']}% used"
    if issue.get('unverified') and action!='Resolved':detail+=' · Last known reading'
    message=f"{badge} · PVE Pulse / pve1\n{issue['name']} · {action}\n{detail}\n{when}"
    db.execute('INSERT INTO tg_queue(destination,message) VALUES(?,?)',(dest[0],message))

def status(db):
    row=db.execute('SELECT sent,problem,destination FROM tg_state WHERE id=1').fetchone()
    return dict(provider=("LINE" if row[2].startswith("line:") else "Telegram") if row else None,enabled=bool(row),sent=row[0] if row else None,problem=row[1] if row else None,
                pending=db.execute('SELECT count(*) FROM tg_queue').fetchone()[0])

def deliver(database,folder):
    with database() as db:
        row=db.execute('SELECT id,destination,message,attempts,due FROM tg_queue ORDER BY id LIMIT 1').fetchone()
    if not row or row[4]>time.time():return False
    ident,destination,message,attempts,_=row
    try:
        if destination.startswith('line:'):
            with database() as db:
                db.execute('INSERT OR IGNORE INTO line_retry VALUES(?,?)',(ident,int(time.time())))
                started=db.execute('SELECT started FROM line_retry WHERE id=?',(ident,)).fetchone()[0]
            if time.time()-started>=86300:
                raise line_notify.LineError('LINE retry window expired',False)
            line_notify.deliver(folder,destination,ident,message)
        else:
            cfg=config(folder)
            if not cfg or cfg['destination']!=destination:
                raise DeliveryError('Pair Telegram again on dashboard')
            result=api(cfg['token'],'sendMessage',chat_id=cfg['chat'],text=message)
            if not result.get('message_id'):
                raise DeliveryError('Telegram did not confirm delivery')
    except line_notify.LineError as e:
        delay=min(900,10*2**min(7,attempts))
        with database() as db:
            db.execute('UPDATE tg_queue SET attempts=attempts+1,due=? WHERE id=?',
                       (int(time.time())+delay if e.retry else 9999999999,ident))
            db.execute('UPDATE tg_state SET problem=? WHERE destination=?',
                       (str(e)+(' · Retrying' if e.retry else ' · Delivery paused, pair again'),destination))
        return False
    except DeliveryError as e:
        delay=max(e.wait,min(900,10*2**min(7,attempts)))
        with database() as db:
            db.execute('UPDATE tg_queue SET attempts=attempts+1,due=? WHERE id=?',(int(time.time())+delay,ident))
            db.execute('UPDATE tg_state SET problem=? WHERE destination=?',(str(e),destination))
        return False
    with database() as db:
        db.execute('DELETE FROM tg_queue WHERE id=?',(ident,))
        db.execute('DELETE FROM line_retry WHERE id=?',(ident,))
        db.execute('UPDATE tg_state SET sent=?,problem=NULL WHERE destination=?',(int(time.time()),destination))
    return True

def worker(database,folder,stop):
    while not stop.is_set():
        try:
            sent=deliver(database,folder)
        except Exception as error:
            print('Notification worker:',type(error).__name__,flush=True)
            sent=False
        stop.wait(1.2 if sent else 5)

def match_chat(updates,nonce):
    for item in updates:
        msg=item.get('message',{})
        chat=msg.get('chat',{})
        if (msg.get('text')=='/start '+nonce and chat.get('type')=='private'
                and chat.get('id')==msg.get('from',{}).get('id') and chat.get('id')):
            return chat['id']

def pair(folder,database):
    if not sys.stdin.isatty():raise DeliveryError('Run setup in a private interactive terminal')
    token=getpass.getpass('Telegram bot token (hidden): ').strip()
    bot=api(token,'getMe')
    if api(token,'getWebhookInfo').get('url'):
        raise DeliveryError('This bot has a webhook. Create a dedicated bot in BotFather.')
    nonce=secrets.token_urlsafe(24)
    print('Open this private link in Telegram and press Start within five minutes.')
    print('https://t.me/'+bot['username']+'?start='+nonce,flush=True)
    end=time.monotonic()+300
    offset=None
    while time.monotonic()<end:
        args={'timeout':8}
        if offset is not None:args['offset']=offset
        updates=api(token,'getUpdates',**args)
        chat=match_chat(updates,nonce)
        if chat:break
        if updates:offset=updates[-1]['update_id']+1
    else:raise DeliveryError('Pairing expired. Run setup again.')
    proof=secrets.token_hex(3)
    api(token,'sendMessage',chat_id=chat,text='PVE Pulse pairing code · '+proof)
    if input('Enter the pairing code received in your private chat: ').strip()!=proof:
        raise DeliveryError('Code mismatch. No changes saved.')
    cfg=dict(token=token,chat=chat,destination=secrets.token_hex(16))
    with tempfile.NamedTemporaryFile(mode='w',dir=folder,delete=False) as f:
        json.dump(cfg,f)
    with database() as db:
        db.execute('DELETE FROM tg_queue')
        db.execute('INSERT OR REPLACE INTO tg_state VALUES(1,?,NULL,NULL)',(cfg['destination'],))
        for (payload,) in db.execute('SELECT payload FROM active_alerts'):
            enqueue(db,int(time.time()),'Active when paired',json.loads(payload))
        os.replace(f.name,folder/'telegram.json')
    print('Paired. Current issues and future status changes will be sent to this chat.')

if __name__=='__main__':
    import pulse
    pulse.init()
    try:
        if sys.argv[1:]==['--disable']:
            with pulse.database() as db:
                db.execute("DELETE FROM tg_state WHERE destination NOT LIKE 'line:%'")
                db.execute("DELETE FROM tg_queue WHERE destination NOT LIKE 'line:%'")
                (pulse.CFG/'telegram.json').unlink(missing_ok=True)
            print('Telegram disabled.')
        elif sys.argv[1:]==['--status']:
            with pulse.database() as db:print(status(db))
        else:pair(pulse.CFG,pulse.database)
    except (KeyboardInterrupt,EOFError):sys.exit('Cancelled.')
    except DeliveryError as exc:sys.exit(str(exc))
