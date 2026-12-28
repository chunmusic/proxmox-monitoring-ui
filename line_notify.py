"""LINE Messaging API adapter and private recipient setup."""
import getpass
import http.client
import json
import os
import re
import secrets
import sys
import tempfile
import time
import uuid

class LineError(Exception):
    def __init__(self, message, retry=True):
        self.retry=retry
        super().__init__(message)

def push(token, user, text, retry_key):
    if not re.fullmatch(r'U[0-9a-f]{32}',user):
        raise LineError('Use Your user ID from Basic settings',False)
    if not re.fullmatch(r'[!-~]{12,4096}',token):
        raise LineError('Check the channel access token',False)
    conn=http.client.HTTPSConnection('api.line.me',timeout=12)
    try:
        conn.request('POST','/v2/bot/message/push',
                     json.dumps({'to':user,'messages':[{'type':'text','text':text}]}).encode(),
                     {'Authorization':'Bearer '+token,'Content-Type':'application/json',
                      'X-Line-Retry-Key':retry_key})
        response=conn.getresponse()
        response.read()
        if response.status==200:return
        if response.status==409 and response.getheader('X-Line-Accepted-Request-Id'):return
        raise LineError('LINE HTTP '+str(response.status),response.status>=500)
    except (OSError,http.client.HTTPException):
        raise LineError('LINE connection error') from None
    finally:
        conn.close()

def deliver(folder,destination,ident,message):
    path=folder/'line.json'
    try:
        if path.stat().st_mode & 0o077:raise LineError('Private file permissions required',False)
        cfg=json.loads(path.read_text())
        if cfg['destination']!=destination:raise LineError('Pair LINE again',False)
        key=str(uuid.uuid5(uuid.NAMESPACE_URL,destination+'/'+str(ident)))
        push(cfg['token'],cfg['user'],message,key)
    except (KeyError,TypeError,ValueError,OSError):
        raise LineError('Check private LINE configuration',False) from None

def pair(folder,database):
    from telegram_notify import enqueue
    if not sys.stdin.isatty():raise LineError('Use a private interactive terminal')
    token=getpass.getpass('LINE channel access token (hidden): ').strip()
    user=getpass.getpass('Your user ID from Basic settings (hidden): ').strip()
    proof=str(secrets.randbelow(1000000)).zfill(6)
    push(token,user,'PVE Pulse pairing code · '+proof+'\nDo not share this code.',str(uuid.uuid4()))
    if input('Enter the six-digit code sent to your LINE account: ').strip()!=proof:
        raise LineError('Code mismatch. No changes saved.')
    cfg=dict(token=token,user=user,destination='line:'+secrets.token_hex(16))
    with tempfile.NamedTemporaryFile(mode='w',dir=folder,delete=False) as f:
        json.dump(cfg,f)
    try:
        with database() as db:
            db.execute('DELETE FROM tg_queue')
            db.execute('INSERT OR REPLACE INTO tg_state VALUES(1,?,NULL,NULL)',(cfg['destination'],))
            for (payload,) in db.execute('SELECT payload FROM active_alerts'):
                enqueue(db,int(time.time()),'Active when paired',json.loads(payload))
            os.replace(f.name,folder/'line.json')
    finally:
        if os.path.exists(f.name):os.unlink(f.name)
    print('LINE paired. Current issues and future alert changes will go to this account.')

if __name__=='__main__':
    import pulse
    pulse.init()
    try:
        if sys.argv[1:]==['--status']:
            with pulse.database() as db:print(pulse.telegram_notify.status(db))
        elif sys.argv[1:]==['--disable']:
            with pulse.database() as db:
                db.execute("DELETE FROM tg_state WHERE destination LIKE 'line:%'")
                db.execute("DELETE FROM tg_queue WHERE destination LIKE 'line:%'")
                (pulse.CFG/'line.json').unlink(missing_ok=True)
            print('LINE disabled.')
        elif len(sys.argv)==1:pair(pulse.CFG,pulse.database)
        else:sys.exit('Use --status or --disable, or run without arguments to pair.')
    except (EOFError,KeyboardInterrupt):sys.exit('Cancelled.')
    except LineError as error:sys.exit(str(error))
