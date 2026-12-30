import unittest, tempfile, time
from pathlib import Path
from unittest.mock import patch
import pulse

class CollectorTest(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg=Path(tmp.name)
        p=patch.multiple(pulse,CFG=cfg,DB=cfg/'state.db',snapshot={},last_error=None)
        p.start()
        self.addCleanup(p.stop)
        pulse.init()
        (cfg/'token').write_text('monitor@pve!reader=example')
        self.resources=[dict(id="node/pve1",node="pve1",type="node",status="online",maxcpu=4,cpu=.23,mem=24,maxmem=32),
            dict(id="lxc/102",vmid=102,node="pve1",type="lxc",name="web",status="running"),
            dict(id="storage/pve1/vol",node="pve1",type="storage",storage="vol",disk=4,maxdisk=8)]
    def fake(self,path,token):
        if path=='cluster/resources':return self.resources
        if 'tasks' in path:return [dict(type='vzdump',starttime=int(time.time()),status='OK',id=102)]
        return []
    def test_switch(self):
        with patch.object(pulse,'api',side_effect=pulse.Problem("401")):
            pulse.collect()
            self.assertEqual(pulse.data(24)['source'],'local')
        with patch.object(pulse,'api',side_effect=self.fake):
            pulse.collect()
            s=pulse.data(24)
            self.assertEqual(s['source'],'pve')
            self.assertEqual(s['machines'][-1]['cpu'],23)
            self.assertEqual(s['machines'][-1]['mem'],75)
            self.assertEqual(s['machines'][0]['availability'],100)
            self.assertEqual(s['machines'][0]['bins'].count(None),259)
            self.assertTrue(any(e.get('backup') for e in s['events']))
            self.assertEqual(s['disks'][0]['used'],4)
            self.assertNotIn('example',str(s))
    def test_empty(self):
        with self.assertRaises(pulse.Problem):pulse.inventory([])
    def test_pin(self):
        with patch.object(pulse.http.client,'HTTPSConnection') as conn:
            conn.return_value.sock.getpeercert.return_value=b'wrong'
            with self.assertRaises(pulse.Problem):pulse.api("nodes","bad")
            conn.return_value.request.assert_not_called()

class LanTest(unittest.TestCase):
    def test_direct_access(self):
        headers={"Host":"192.0.2.10:3443"}
        self.assertTrue(pulse.allowed("192.0.2.42",headers))
        self.assertFalse(pulse.allowed("198.51.100.42",headers))
        self.assertFalse(pulse.allowed("203.0.113.7",headers))
        self.assertFalse(pulse.allowed("192.0.2.2",{"Host":"other.example:3443"}))
        self.assertFalse(pulse.allowed("192.0.2.2",dict(headers,Forwarded="for=203.0.113.7")))

class HistoryTest(unittest.TestCase):
    def test_guest_metrics(self):
        end = 4000000
        machines = [dict(key=k) for k in ('qemu/101', 'lxc/102', 'qemu/103', 'node/pve1')]
        with tempfile.TemporaryDirectory() as tmp, patch.multiple(
                pulse, DB=Path(tmp)/'samples.db', snapshot=dict(ts=end, machines=machines)):
            pulse.init()
            with pulse.database() as db:
                db.executemany('INSERT INTO samples VALUES(?,?,?,?,?,NULL,NULL)', [
                    (end-25000, 'qemu/101', 1, 50, 60),
                    (end-90, 'qemu/101', 1, 8, 55),
                    (end-30, 'qemu/101', 0, 0, 0),
                    (end, 'lxc/102', 1, 42, 73),
                    (end, 'node/pve1', 1, 99, 98),
                ])
            self.assertEqual(pulse.guest_metrics('qemu/101', 6)['history'],
                             [(end-90, 8, 55), (end-30, None, None)])
            self.assertEqual(pulse.guest_metrics('qemu/101', 24)['history'][0], (end-25000, 50, 60))
            self.assertEqual(pulse.guest_metrics('lxc/102', 24)['history'], [(end, 42, 73)])
            self.assertEqual(pulse.guest_metrics('qemu/103', 24)['history'], [])
            self.assertIsNone(pulse.guest_metrics('qemu/999', 24))

    def test_partial_history_and_node_scope(self):
        with tempfile.TemporaryDirectory() as tmp, patch.multiple(pulse, DB=Path(tmp)/'history.db',snapshot={
            'ts':4000000,'events':[],'machines':[{'key':'node/pve1'}]}):
            pulse.init()
            with pulse.database() as db:
                db.executemany('INSERT INTO samples VALUES(?,?,?,?,?,?,?)',
                    [(4000000-i*30,'node/pve1',i%2,10,30,1,2) for i in range(30)])
            for hours in [6,24,168,720]:
                state=pulse.data(hours)
                self.assertEqual(len(state['history']),30)
                self.assertEqual(state['machines'][0]['availability'],50)
                self.assertIn(None,state['machines'][0]['bins'])
            machines,_=pulse.inventory([dict(type='node',id='node/'+n,node=n) for n in ('pve1','pve2')])
            self.assertEqual([g['name'] for g in machines],['pve1'])

class SignalTest(unittest.TestCase):
    def test_storage(self):
        disks=[dict(name="reserved",total=100,used=85,available=0),
               dict(name="critical",total=100,used=95),
               dict(name="warn",total=100,used=90),
               dict(name="ok",total=100,used=89),
               dict(name="unknown",total=None,used=None)]
        self.assertEqual([i["severity"] for i in pulse.capacity_issues(disks)],["critical","critical","warning"])
    def test_poll_error(self):
        with tempfile.TemporaryDirectory() as tmp,patch.multiple(pulse,DB=Path(tmp)/'db',snapshot={'ts':1000,'machines':[{'key':'node/pve1'}],'events':[]}):
            pulse.init()
            with pulse.database() as db:
                db.executemany('INSERT INTO polls VALUES(?,?,?)',[(901,1,5),(931,1,10),(961,0,None)])
            s=pulse.data(24)
            self.assertEqual(s['inventory_polls'],dict(count=3,failed=1,p95=10))
            self.assertEqual(s['machines'][0]['coverage'],0)
            self.assertIsNone(s['machines'][0]['availability'])

class AlertLifecycle(unittest.TestCase):
    def test_alert_transitions(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(pulse,'DB',Path(tmp)/'alerts.db'):
            pulse.init()
            def sample(n,used=None,err='',warnings=()):
                disks=[] if used is None else [dict(name='pool',used=used,total=100,active=1,available=100-used)]
                with pulse.database() as db:
                    return pulse.record_alerts(db,n,disks,err,warnings)
            self.assertFalse(sample(1,89)[0])
            self.assertEqual(sample(2,90)[0][0]['severity'],'warning')
            self.assertEqual(sample(3,91)[0][0]['since'],2)
            self.assertEqual(sample(4,95)[0][0]['severity'],'critical')
            pulse.init()
            disk,check=sample(5,None,'API down')
            self.assertTrue(disk[0]['unverified'])
            self.assertEqual(disk[0]['last_seen'],4)
            self.assertEqual(check[0]['severity'],'critical')
            sample(6,None,'API down')
            self.assertFalse(sample(7,99)[0][0].get('unverified'))
            self.assertEqual(sample(8,80),([],[]))
            sample(9,80)
            with pulse.database() as db:
                self.assertEqual([r[0] for r in db.execute("SELECT action FROM alert_history WHERE name='pool' ORDER BY ts")],
                    ['Opened','Changed','Verification lost','Confirmed','Resolved'])
            self.assertEqual(sample(10,80,warnings=['Node offline'])[1][0]['severity'],'critical')
            self.assertEqual(sample(11,80),([],[]))
