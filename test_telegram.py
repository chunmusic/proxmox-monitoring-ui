import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import pulse
import telegram_notify as tg

class TelegramTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cfg=Path(tmp.name)
        db=patch.object(pulse,'DB',self.cfg/'db')
        db.start()
        self.addCleanup(db.stop)
        pulse.init()
    def sample(self,n,used):
        disk=dict(name='pool',active=1,available=100-used,used=used,total=100)
        with pulse.database() as db:pulse.record_alerts(db,n,[disk],'',[])
    def status(self):
        with pulse.database() as db:return tg.status(db)
    def pair(self):
        def fake(token,method,**args):
            if method=='getMe':return {'username':'example_bot'}
            if method=='getWebhookInfo':return {}
            if method=='getUpdates':return [{'message':{'chat':{'id':77,'type':'private'},'from':{'id':77},'text':'/start nonce'}}]
            if method=='sendMessage':return {'message_id':123}
            raise AssertionError(method)
        with patch.object(tg,'api',side_effect=fake),patch('sys.stdin.isatty',return_value=True),patch('getpass.getpass',return_value='000000:'+'x'*36),patch('secrets.token_urlsafe',return_value='nonce'),patch('secrets.token_hex',return_value='fixture'),patch('builtins.input',return_value='fixture'),patch('builtins.print'):
            tg.pair(self.cfg,pulse.database)
    def test_pair_queue_recover(self):
        self.sample(1,91)
        self.assertEqual(self.status()['pending'],0)
        self.pair()
        self.assertEqual((self.cfg/'telegram.json').stat().st_mode&0o777,0o600)
        self.sample(2,91)
        self.sample(3,96)
        self.sample(4,80)
        self.assertEqual(self.status()['pending'],3)
        pulse.init()
        with patch.object(tg,'api',return_value={'message_id':123}) as send:
            for i in range(3):self.assertTrue(tg.deliver(pulse.database,self.cfg))
            self.assertFalse(tg.deliver(pulse.database,self.cfg))
            for call,label in zip(send.call_args_list,['Warning','Critical','Recovery']):
                self.assertIn(label,call.kwargs['text'])
                self.assertEqual(call.kwargs['chat_id'],77)
        self.assertEqual(self.status()['pending'],0)
        self.assertNotIn('fixture',json.dumps(self.status()))
    def test_retry(self):
        self.pair()
        self.sample(1,96)
        with patch.object(tg,'api',side_effect=tg.DeliveryError('Telegram HTTP 429',60)) as send:
            for i in range(2):self.assertFalse(tg.deliver(pulse.database,self.cfg))
            self.assertEqual(send.call_count,1)
        self.assertEqual(self.status()['pending'],1)
        with patch('time.time',return_value=9999999999),patch.object(tg,'api',return_value={'message_id':12}):
            self.assertTrue(tg.deliver(pulse.database,self.cfg))
        self.assertIsNone(self.status()['problem'])
    def test_private_link(self):
        for text,kind in [('/start other','private'),('/start nonce','group')]:
            msg={'chat':{'id':77,'type':kind},'from':{'id':77},'text':text}
            self.assertIsNone(tg.match_chat([{'message':msg}],'nonce'))
