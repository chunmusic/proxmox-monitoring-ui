import asyncio
import unittest
from unittest.mock import patch

import httpx
import web


class WebTests(unittest.IsolatedAsyncioTestCase):
    async def test_updates(self):
        updates = web.Updates()
        first, second = updates.stream(), updates.stream()
        for stream in (first, second):
            self.assertEqual(await anext(stream), 'data: 0\n\n')
        waiting = asyncio.gather(anext(first), anext(second))
        await asyncio.sleep(0)
        await updates.publish()
        self.assertEqual(await asyncio.wait_for(waiting, 2), ['data: 1\n\n'] * 2)
        await updates.publish()
        await updates.publish()
        self.assertEqual(await anext(first), 'data: 3\n\n')
        self.assertEqual(await anext(updates.stream()), 'data: 3\n\n')

    async def test_routes(self):
        transport = httpx.ASGITransport(app=web.app, client=('192.0.2.42', 3210))
        async with httpx.AsyncClient(transport=transport, base_url='https://192.0.2.10:3443') as client:
            for path in ('/', '/app.js', '/vue.runtime.global.prod.js'):
                response = await client.get(path)
                self.assertEqual(response.status_code, 200)
                self.assertIn("default-src 'self'", response.headers['content-security-policy'])
            for path in ('/api/events', '/api/state', '/api/guests/lxc/102/events', '/'):
                response = await client.get(path, headers={'X-Forwarded-For': '192.0.2.2'})
                self.assertEqual(response.status_code, 403)
            self.assertEqual((await client.get('/pulse.py')).status_code, 404)
            self.assertEqual((await client.get('/api/state?hours=0')).status_code, 400)
            with patch.object(web.pulse, 'data', return_value={'ts': 1}) as read:
                self.assertEqual((await client.get('/api/state?hours=168')).json(), {'ts': 1})
                read.assert_called_once_with(168)

    async def test_guest_history(self):
        transport = httpx.ASGITransport(app=web.app, client=('192.0.2.42', 3210))
        async with httpx.AsyncClient(transport=transport, base_url='https://192.0.2.10:3443') as client:
            path = '/api/guests/qemu/101/events'
            with patch.object(web.pulse, 'guest_activity', return_value={'events': []}) as read:
                self.assertEqual((await client.get(path + '?hours=6')).json(), {'events': []})
                read.assert_called_once_with('qemu/101', 6)
                read.return_value = None
                self.assertEqual((await client.get(path)).status_code, 404)
                self.assertEqual((await client.get(path + '?hours=3')).status_code, 400)
                self.assertEqual((await client.get('/api/guests/node/101/events')).status_code, 400)
