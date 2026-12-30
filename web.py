"""Single-worker ASGI server for PVE Pulse."""
import asyncio
import logging
import threading
from contextlib import asynccontextmanager
from http.server import ThreadingHTTPServer

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, Response, StreamingResponse

import pulse
import telegram_notify

ASSETS = {
    'index.html', 'app.js', 'style.css', 'lucide.min.js',
    'vue.runtime.global.prod.js', 'dm.woff2', 'inter.woff2', 'thai.woff2',
}
HEADERS = {
    'Cache-Control': 'no-store',
    'X-Content-Type-Options': 'nosniff',
    'Content-Security-Policy': "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'",
}


class Updates:
    """Each viewer needs only the most recent revision, even after a slow read."""

    def __init__(self):
        self.changed = asyncio.Condition()
        self.revision = 0

    async def publish(self):
        async with self.changed:
            self.revision += 1
            self.changed.notify_all()

    async def stream(self):
        seen = -1
        while True:
            try:
                async with self.changed:
                    await asyncio.wait_for(
                        self.changed.wait_for(lambda: self.revision != seen), 15
                    )
                    seen = self.revision
            except TimeoutError:
                yield ': keepalive\n\n'
            else:
                # Send on every connection so missed updates are recovered.
                yield f'data: {seen}\n\n'


async def monitor(updates):
    loop = asyncio.get_running_loop()
    while True:
        start = loop.time()
        try:
            await asyncio.to_thread(pulse.collect)
        except Exception:
            logging.exception('Collection failed')
        else:
            await updates.publish()
        await asyncio.sleep(max(1, 30 - (loop.time() - start)))


@asynccontextmanager
async def lifespan(app):
    pulse.init()
    app.state.updates = Updates()
    stop = threading.Event()
    worker = threading.Thread(target=telegram_notify.worker,
                              args=(pulse.database, pulse.CFG, stop), daemon=True)
    worker.start()
    collector = asyncio.create_task(monitor(app.state.updates))
    try:
        yield
    finally:
        stop.set()
        collector.cancel()
        await asyncio.gather(collector, return_exceptions=True)


app = FastAPI(lifespan=lifespan, openapi_url=None, docs_url=None, redoc_url=None)


@app.middleware('http')
async def restrict(request: Request, call_next):
    if not request.client or not pulse.allowed(request.client.host, request.headers):
        return Response(status_code=403, headers=HEADERS)
    response = await call_next(request)
    response.headers.update(HEADERS)
    return response


@app.get('/api/events')
async def events(request: Request):
    return StreamingResponse(request.app.state.updates.stream(),
                             media_type='text/event-stream',
                             headers={'X-Accel-Buffering': 'no'})


@app.get('/api/guests/{kind}/{vmid}/events')
def guest_events(kind: str, vmid: int, hours: str = '24'):
    if kind not in {'qemu', 'lxc'} or hours not in {'6', '24', '168', '720'}:
        return Response(status_code=400)
    result = pulse.guest_activity(f'{kind}/{vmid}', int(hours))
    return Response(status_code=404) if result is None else result


@app.get('/api/guests/{kind}/{vmid}/metrics')
def guest_metrics(kind: str, vmid: int, hours: str = '24'):
    if kind not in {'qemu', 'lxc'} or hours not in {'6', '24', '168', '720'}:
        return Response(status_code=400)
    result = pulse.guest_metrics(f'{kind}/{vmid}', int(hours))
    return Response(status_code=404) if result is None else result


@app.get('/api/state')
def state(hours: str = '24'):
    if hours not in {'6', '24', '168', '720'}:
        return Response(status_code=400)
    return pulse.data(int(hours))


@app.get('/')
@app.get('/{asset}')
async def static_asset(asset: str = 'index.html'):
    if asset not in ASSETS:
        return Response(status_code=404)
    return FileResponse(pulse.PUBLIC / asset)


if __name__ == '__main__':
    try:
        redirect = ThreadingHTTPServer((pulse.BIND, 3000), pulse.Redirect)
        threading.Thread(target=redirect.serve_forever, daemon=True).start()
    except OSError:
        logging.warning('Redirect port busy')
    uvicorn.run(app, host=pulse.BIND, port=3443, proxy_headers=False,
                access_log=False, timeout_graceful_shutdown=5,
                ssl_certfile=str(pulse.CFG / 'server.pem'),
                ssl_keyfile=str(pulse.CFG / 'server.key'))
