import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
import pulse, line_notify as line, telegram_notify as queue

class LineTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name)
        db=patch.object(pulse,'DB',self.folder/'state.db')
        db.start()
        self.addCleanup(db.stop)
        pulse.init()
        self.sample(1,98)

    def sample(self,n,used):
        with pulse.database() as db:
            pulse.record_alerts(db,n,[dict(name='pool',active=1,available=100-used,used=used,total=100)],'',[])

    def pair(self,code='123456'):
        with patch('sys.stdin.isatty',return_value=True),patch('getpass.getpass',side_effect=['fake-token-12345','U'+'0'*32]),patch('secrets.randbelow',return_value=123456),patch('builtins.input',return_value=code),patch('builtins.print'),patch.object(line,'push') as msg:
            line.pair(self.folder,pulse.database)
            self.assertNotIn('pool',msg.call_args.args[2])
    def status(self):
        with pulse.database() as db:return queue.status(db)

    def test_wrong_code(self):
        with self.assertRaises(line.LineError):self.pair('bad')
        self.assertFalse(self.status()['enabled'])
        self.assertFalse((self.folder/'line.json').exists())

    def test_delivery(self):
        self.pair()
        self.assertEqual((self.folder/'line.json').stat().st_mode&0o777,0o600)
        self.sample(2,98)
        self.sample(3,80)
        self.assertEqual(self.status()['pending'],2)
        with patch.object(line,'push',side_effect=[line.LineError('timeout'),None,None]) as send:
            self.assertFalse(queue.deliver(pulse.database,self.folder))
            with pulse.database() as db:db.execute('UPDATE tg_queue SET due=0')
            pulse.init()
            self.assertTrue(queue.deliver(pulse.database,self.folder))
            self.assertTrue(queue.deliver(pulse.database,self.folder))
            self.assertEqual(send.call_args_list[0].args[3],send.call_args_list[1].args[3])
            self.assertIn('Recovery',send.call_args.args[2])
        self.assertEqual(self.status()['provider'],'LINE')
        self.assertIsNone(self.status()['problem'])
        self.assertNotIn('fake-token',str(self.status()))

    def test_http(self):
        with patch('http.client.HTTPSConnection') as conn:
            response=conn.return_value.getresponse.return_value
            for status in [200,409,401,500]:
                response.status=status
                response.getheader.return_value='accepted-id'
                args=('test-channel-token','U'+'a'*32,'test','key')
                if status in (200,409):line.push(*args)
                else:
                    with self.assertRaises(line.LineError) as error:line.push(*args)
                    self.assertEqual(error.exception.retry,status==500)
            self.assertEqual(conn.return_value.request.call_args.args[1],'/v2/bot/message/push')
