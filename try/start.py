#!/usr/bin/env python3
"""The dashboard to try out on any PC: the real server, a made-up floor that feeds it, and a test panel to press things.

By Ethan Brady & Ryan Raikes, 23 Dec 2026. On Windows double-click START; elsewhere: python3 try/start.py

The server is the one the paging laptop gets, not a line changed. Two things are different: its clock can be moved ahead
(so nobody has to wait an hour to see INACTIVE), and its database lies in a folder of its own. It touches no PLC, no
board and not the paging laptop. Python's own library only, 3.6 or newer.

  --network    let other screens on the network open it too (a TV, a phone); without it only this PC can
  --fresh      a new made-up floor: what was kept from before is thrown away
"""
import argparse
import json
import logging
import os
import secrets
import socket
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import ThreadingMixIn
from urllib.parse import parse_qs, urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
SERVER = os.path.join(os.path.dirname(HERE), 'server')
sys.path[:0] = [HERE, SERVER]
import made_up_floor as M  # noqa: E402
import p833_dash_server as D  # noqa: E402

PASSWORD = 'test'                                         # any name goes with it
DAYS = 66                                                 # of made-up time before today: a whole month is in it
JUMPS = (300, 3600, 28800)
KEPT = ('p833_dash.db', 'p833_dash.db-wal', 'p833_dash.db-shm', 'calls.csv', 'log.txt')        # what --fresh throws away
FILES = {'/': ('panel.html', 'text/html; charset=utf-8'), '/panel.js': ('panel.js', 'text/javascript; charset=utf-8'),
         '/panel.css': ('panel.css', 'text/css; charset=utf-8')}


class Clock:
    """time, as the server's own modules use it, but it can be put ahead"""
    ahead = 0.0

    def __getattr__(self, name):
        return getattr(time, name)

    def time(self):
        return time.time() + self.ahead

    def localtime(self, t=None):
        return time.localtime(self.time() if t is None else t)

    def strftime(self, words, t=None):
        return time.strftime(words, self.localtime() if t is None else t)


class Panel(BaseHTTPRequestHandler):
    """the test panel: it shows the made-up floor and passes the buttons on to it"""
    server_version, sys_version, timeout = 'P833Test', '', 30
    floor = clock = links = None                          # set in main()

    def log_message(self, fmt, *args):
        pass

    def reply(self, status, data, kind='application/json'):
        data = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_response(status)
        for k, v in (('Content-Type', kind), ('Content-Length', str(len(data))), ('Cache-Control', 'no-store'),
                     ('X-Content-Type-Options', 'nosniff'), ('X-Frame-Options', 'DENY'), ('Content-Security-Policy',
                      "default-src 'none'; img-src 'self'; style-src 'self'; script-src 'self'; connect-src 'self'")):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        url = urlsplit(self.path)
        name = url.path[8:] if url.path.startswith('/static/') else ''
        if url.path in FILES or name in D.STATIC:
            path, kind = (os.path.join(HERE, FILES[url.path][0]), FILES[url.path][1]) if url.path in FILES else (
                os.path.join(SERVER, 'static', name), D.STATIC[name])
            with open(path, 'rb') as f:
                return self.reply(200, f.read(), kind)
        f, q = self.floor, parse_qs(url.query)
        if url.path == '/list':                           # what does not change: the machines' own alarms
            return self.reply(200, {'dash': self.links, 'password': PASSWORD, 'machines': [
                {'key': k, 'name': m.table['name'], 'rejects': m.table['counts_rejects'], 'alarms': [
                    [n, a[1]] for n, a in sorted(m.table['alarms'].items()) if a[0] in ('down', 'stop')],
                 'often': m.often[0]} for k, m in f.machines.items()]})
        if url.path == '/floor':
            key, clock = q.get('m', [''])[0], self.clock.strftime('%I:%M:%S %p').lstrip('0')
            return self.reply(200, {'clock': '%s %s' % (D.P.day(self.clock.time()), clock), 'alive': f.alive,
                                    'ahead': int(self.clock.ahead), 'machines': f.state(),
                                    'wire': f.words(key) if key in f.machines else [],
                                    'left': f.left(key) if key in f.machines else [0, 0, 0]})
        return self.reply(404, {'said': 'There is no such page.'})

    def do_POST(self):
        """a button. The header is ours: a page from elsewhere can't send it, so nobody else presses here"""
        raw = self.rfile.read(min(2000, int(self.headers.get('Content-Length') or 0)))
        if self.headers.get('X-Test-Panel') != '1':
            return self.reply(403, {'said': 'Not from the test panel.'})
        f = self.floor
        try:
            q = json.loads(raw.decode())
            what, n = str(q['do']), int(q.get('n') or 0)
            if what == 'jump':
                if n not in JUMPS:
                    raise ValueError(n)
                f.jump(n)
            elif what == 'alive':
                f.alive = bool(n)
            elif what in ('home', 'back'):
                f.everybody(what == 'back')
            elif hasattr(f, 'do_' + what):
                said = f.do(str(q['m']), what, n)
                return self.reply(200, {'said': said})
            else:
                raise ValueError(what)
        except (KeyError, ValueError, TypeError):
            return self.reply(400, {'said': 'There is no such button.'})
        return self.reply(200, {'said': ''})


class PanelServer(ThreadingMixIn, HTTPServer):
    daemon_threads = True
    server_bind = D.Server.server_bind                    # (it does not ask the network for this PC's name)


def lone(cls):
    """on Windows two programs could listen on one port at once, and nobody would know who answers: not here"""
    if os.name != 'nt':
        return cls

    class Lone(cls):
        allow_reuse_address = False

        def server_bind(self):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            super().server_bind()
    return Lone


def my_address():                                         # this PC's on the network. (Nothing is sent)
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(('10.254.254.254', 1))
        return s.getsockname()[0]
    except OSError:
        return ''
    finally:
        s.close()


def home():                                               # where the test keeps its database
    if os.name == 'nt' and os.environ.get('LOCALAPPDATA'):
        return os.path.join(os.environ['LOCALAPPDATA'], 'Plasti-Dash test')
    return os.path.join(os.path.expanduser('~'), '.p833-dashboard-test')


def main(argv=None):
    p = argparse.ArgumentParser(description='Plasti-Dash, to try out with a made-up floor')
    p.add_argument('--network', action='store_true')
    p.add_argument('--fresh', action='store_true')
    p.add_argument('--port', type=int, default=8834)
    p.add_argument('--data', default=home())
    p.add_argument('--days', type=float, default=DAYS)
    p.add_argument('--quiet', action='store_true', help='do not open the browser')
    a = p.parse_args(argv)
    print('\n  PLASTI-DASH, TO TRY OUT WITH A MADE-UP FLOOR\n  By Ethan Brady & Ryan Raikes\n')
    os.makedirs(a.data, exist_ok=True)
    listen = '0.0.0.0' if a.network else '127.0.0.1'
    cfg = D.load_config(os.path.join(HERE, 'config.json'))
    cfg.update(listen=listen, port=a.port, calls_file=os.path.join(a.data, 'calls.csv'), tls_cert='',
               users_file=os.path.join(a.data, 'users.json'), copy_folder='', banner='TEST: MADE-UP FLOOR')
    clock = Clock()
    D.time = D.P.time = D.S.time = clock
    try:                                                  # the ports first: a second one must not touch the database
        panel = lone(PanelServer)((listen, a.port + 1), Panel)
        server = lone(D.Server)((listen, a.port), None)
    except OSError:
        print('  It runs already: look for its other window, or for its page in the browser,\n'
              '  http://127.0.0.1:%d/   (Or another program uses port %d or %d.)\n' % (a.port + 1, a.port, a.port + 1))
        return 1
    for name in KEPT if a.fresh else ():
        if os.path.exists(os.path.join(a.data, name)):
            os.remove(os.path.join(a.data, name))
    logging.basicConfig(level=logging.INFO, filename=os.path.join(a.data, 'log.txt'), filemode='w',
                        format='%(asctime)s %(levelname)s %(message)s')
    app = D.App(cfg, a.data, secrets.token_hex(16), PASSWORD)
    app.store.clock = clock.time
    server.app = server.RequestHandlerClass.app = app
    floor = M.Floor(app.store, clock, a.port, app.key, cfg['calls_file'], D.P.LABELS, app.cfg)
    last = max([s.cell.heard or 0 for s in app.store.streams.values()] + [0])
    clock.ahead = max(0.0, last - time.time())            # (the clock was put ahead the last time)

    def tell(part, was=[-1]):
        if int(part * 20) != was[0]:
            was[0] = int(part * 20)
            print('\r  Making up the %s ... %3d %%' % ('time since the last time' if last else 'nine weeks before today',
                                                      100 * part), end='', flush=True)
    floor.history(clock.time(), a.days, tell)
    print('\r  The floor is ready.' + ' ' * 50)
    host = 'http://%s:%d' % ('127.0.0.1', a.port)
    Panel.floor, Panel.clock, Panel.links = floor, clock, a.port
    for run in (server.serve_forever, panel.serve_forever, lambda: app.chores(threading.Event()),
                lambda: floor.run(threading.Event())):
        threading.Thread(target=run, daemon=True).start()
    print('\n  Leave this window open. To stop, close it.\n')
    print('    TEST PANEL   http://127.0.0.1:%d/' % (a.port + 1))
    print('    MONITOR      %s/monitor' % host)
    print('    LOG          %s/log        (any name, password: %s)' % (host, PASSWORD))
    if a.network:
        there = 'http://%s:' % (my_address() or 'THIS-PC')
        print('\n  On a TV or a phone on the same network:\n')
        print('    MONITOR      %s%d/monitor\n    TEST PANEL   %s%d/' % (there, a.port, there, a.port + 1))
    print('', flush=True)
    if not a.quiet:
        webbrowser.open('http://127.0.0.1:%d/' % (a.port + 1))
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == '__main__':
    sys.exit(main())
