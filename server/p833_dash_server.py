#!/usr/bin/env python3
"""Plasti-Dash, the P833 maintenance dashboard: takes the boards' messages, keeps them, and serves the pages.

By Ethan Brady & Ryan Raikes, 23 Dec 2026. It runs beside the paging program on the same laptop, as a program of its own
with a port of its own (8834), so nothing here can hold up a call for help. A monitor on the floor shows its first page.

  POST /data              a board's messages, with the board key of the paging program (header X-P833-Key)
  /monitor /machine /version    no sign-in: they only show, and no person's name is on them
  /log /reports /audits /shift    signed in, with the name and password one pages with: the paging program's accounts,
                          read only

Connections are held to the same limits as the paging program's: each address so many, some kept for the boards, and a
request has to arrive whole within 15 seconds. Python's own library only, 3.6 or newer.

  python3 p833_dash_server.py --config /etc/p833-dash/config.json --state-dir /var/lib/p833-dash
"""
import argparse
import csv
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import socket
import socketserver
import ssl
import sys
import tempfile
import threading
import time
from contextlib import closing
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import p833_dash_pages as P  # noqa: E402
import p833_dash_report as R  # noqa: E402
import p833_dash_report_pages as RP  # noqa: E402
import p833_dash_store as S  # noqa: E402

VERSION, DATED = 'v1.1', '23 Dec 2026'                    # shown in VERSION INFO, and nowhere else
LOG = logging.getLogger('p833-dash')

BOARD_ID = re.compile(r'[A-Za-z0-9_-]{1,32}\Z')
BOOT_ID = re.compile(r'[A-Za-z0-9_-]{1,32}\Z')
BODY_MOST = 8192                                          # a board's post is at most about 1,300 bytes
MSGS_MOST = 64
DIGITS_MOST = 48
MAX_CONNECTIONS, MAX_PER_ADDRESS, KEPT_FOR_BOARDS = 128, 24, 16
SLOT_WAIT_S, MAX_WAITING, REQUEST_DEADLINE_S = 5, 64, 15
COOKIE = 'p833d'
SIGNED = ('/log', '/reports', '/reports.csv', '/audits', '/shift')            # the pages that need a sign-in
SESSION_DAYS, MAX_SESSIONS = 14, 500
NAME_FAILS, ADDRESS_FAILS, FAIL_WINDOW_S = 10, 30, 600    # as the paging program's
ROLES = ('supervisor', 'office', 'admin')
CONFIG = {'listen': '0.0.0.0', 'port': 8834, 'machines': [], 'boards': {}, 'shifts': [], 'banner': '', 'raw_days': 90,
          'users_file': '/var/lib/p833-receiver/users.json', 'calls_file': '/var/log/p833-receiver/calls.csv',
          'tls_cert': '/etc/p833-receiver/tls/cert.pem', 'tls_key': '/etc/p833-receiver/tls/key.pem',
          'copy_folder': '', 'copy_at': '03:30', 'copies': 14}
STATIC = {'dash.css': 'text/css; charset=utf-8', 'dash.js': 'text/javascript; charset=utf-8', 'logo.png': 'image/png',
          'icon.svg': 'image/svg+xml'}


def load_config(path):
    cfg = dict(CONFIG)
    if path:
        with open(path, encoding='utf-8') as f:
            given = json.load(f)
        for k, v in given.items():
            if k.startswith('_'):
                continue
            if k not in CONFIG or not isinstance(v, type(CONFIG[k])):
                raise ValueError('%s: "%s" is not a setting, or not written the right way' % (path, k))
            cfg[k] = v
    if any(not isinstance(x, list) or len(x) != 2 for x in cfg['shifts']):
        raise ValueError('%s: a shift is ["1st shift", "HH:MM"], when it starts' % path)
    cfg['shifts'] = R.in_order(cfg['shifts'])
    cfg['version'], cfg['dated'] = VERSION, DATED
    return cfg


def post_of(body):
    """a board's post, checked: (board, boot, messages, what it says of itself), or None if it is not one"""
    def whole(v, most, least=0):
        return isinstance(v, int) and not isinstance(v, bool) and least <= v <= most
    try:
        d = json.loads(body.decode('utf-8'))
        board, boot, msgs = d['board'], d['boot'], d['msgs']
        info = {k: d[k] for k in ('fw', 'up', 'rssi', 'waiting', 'lost', 'bad')}
        good = (isinstance(board, str) and BOARD_ID.match(board) and isinstance(boot, str) and BOOT_ID.match(boot)
                and isinstance(info['fw'], str) and len(info['fw']) <= 32 and info['fw'].isprintable()
                and all(whole(info[k], 1 << 40) for k in ('up', 'waiting', 'lost', 'bad'))
                and whole(info['rssi'], 200, -200) and isinstance(msgs, list) and len(msgs) <= MSGS_MOST)
        for m in msgs if good else ():
            good = good and (len(m) == 4 and whole(m[0], 1 << 40, 1) and whole(m[1], 8, 1) and isinstance(m[2], str)
                             and 1 <= len(m[2]) <= DIGITS_MOST and not set(m[2]) - set('0123456789')
                             and whole(m[3], 1 << 32))
        return (board, boot, [tuple(m) for m in msgs], info) if good else None
    except (KeyError, TypeError, ValueError, RecursionError):
        return None


# ------------------------------------------------------------------------------------- who may sign in: the paging's own
class People:
    """The paging program's accounts, read out of its file and never written. Its password check, word for word: a
    salted PBKDF2-SHA256 hash. A name that does not exist takes as long, so the time tells nothing."""

    DUMMY = {'salt': '00' * 16, 'iterations': 200000, 'hash': '00' * 32}

    def __init__(self, path, admin_password):
        self.path, self.admin = path, admin_password

    @staticmethod
    def key(name):
        return ' '.join(str(name or '').split()).lower()

    def users(self):
        try:
            with open(self.path, encoding='utf-8') as f:
                u = json.load(f)['users']
            return {k: x for k, x in u.items() if isinstance(x, dict) and x.get('role') in ROLES
                    and isinstance(x.get('name'), str) and self.key(x['name']) == k}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return {}

    def check(self, name, password):
        """{'name', 'role', 'kind', 'account', 'mark'} or None. The admin's own password works with any name"""
        if self.admin and hmac.compare_digest(password.encode('utf-8'), self.admin.encode('utf-8')):
            return {'name': ' '.join(name.split())[:32] or 'admin', 'role': 'admin', 'kind': 'admin', 'account': '',
                    'mark': self.mark(self.admin)}
        u = self.users().get(self.key(name))
        x = u or self.DUMMY
        try:
            got = hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), bytes.fromhex(x['salt']), int(x['iterations']))
            ok = hmac.compare_digest(got, bytes.fromhex(x['hash']))
        except (KeyError, ValueError, TypeError):
            return None
        return {'name': u['name'], 'role': u['role'], 'kind': 'user', 'account': self.key(name),
                'mark': str(u.get('pw_set'))} if u and ok else None

    @staticmethod
    def mark(password):                                   # to see that it changed, without keeping it
        return hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), b'p833-dash', 1000).hex()[:24]

    def still(self, s):                                   # does a sign-in still count: same password, account there
        if s['kind'] == 'admin':
            return bool(self.admin) and s['mark'] == self.mark(self.admin)
        u = self.users().get(s['account'])
        return bool(u) and str(u.get('pw_set')) == s['mark']


class Doors:
    """wrong passwords, counted by address and by name (only their digests are kept, and only for ten minutes)"""

    def __init__(self):
        self.key, self.lock, self.tries = os.urandom(16), threading.Lock(), {}

    def _left(self, who, now):
        t = {k: at for k, at in self.tries.get(who, {}).items() if now - at < FAIL_WINDOW_S}
        self.tries[who] = t
        return len(t)

    def shut(self, address, name):
        now = time.time()
        with self.lock:
            return (self._left(('address', address), now) >= ADDRESS_FAILS
                    or self._left(('name', People.key(name)), now) >= NAME_FAILS)

    def wrong(self, address, name, password):
        now, name = time.time(), People.key(name)
        d = hmac.new(self.key, (name + '\0' + password).encode('utf-8', 'replace'), 'sha256').digest()[:12]
        with self.lock:
            if len(self.tries) > 3000:
                self.tries.clear()
            self.tries.setdefault(('address', address), {})[d] = now
            self.tries.setdefault(('name', name), {})[d] = now


class App:
    def __init__(self, cfg, state_dir, key, admin_password):
        self.cfg, self.key = cfg, key
        self.store = S.Store(os.path.join(state_dir, 'p833_dash.db'), S.load_tables(os.path.join(HERE, 'tables')),
                             cfg['boards'])
        mine = self.store.meta('shifts')                  # (set on SHIFT NOTE: from then on the config's do not count)
        cfg['shifts'], self.next_report = cfg['shifts'] if mine is None else R.in_order(mine), 0
        self.people, self.doors = People(cfg['users_file'], admin_password), Doors()
        self.files = {}
        for name, kind in STATIC.items():
            with open(os.path.join(HERE, 'static', name), 'rb') as f:
                self.files[name] = (kind, f.read())
        self.addresses = set()                            # the boards': some connections are kept for them
        self.calls_told = ''

    # ----------------------------------------------------------------------------------------------------- signed in
    @staticmethod
    def digest(token):
        return hashlib.sha256(token.encode('utf-8', 'replace')).hexdigest()

    def sign_in(self, who):
        token, now, st = secrets.token_urlsafe(32), time.time(), self.store
        with st.lock:
            st.db.execute('INSERT INTO session VALUES(?,?,?,?,?,?,?,?)', (
                self.digest(token), who['name'], who['role'], who['kind'], who['account'], who['mark'], now, now))
            st.db.execute('DELETE FROM session WHERE seen<? OR token IN (SELECT token FROM session ORDER BY seen DESC '
                          'LIMIT -1 OFFSET ?)', (now - SESSION_DAYS * 86400, MAX_SESSIONS))
        return token

    def signed_in(self, token):
        if not token or len(token) > 100:
            return None
        st, now, d = self.store, time.time(), self.digest(token)
        with st.lock:
            s = st.db.execute('SELECT * FROM session WHERE token=? AND seen>=?', (d, now - SESSION_DAYS * 86400)
                              ).fetchone()
            if s and now - s['seen'] > 3600:
                st.db.execute('UPDATE session SET seen=? WHERE token=?', (now, d))
        return dict(s) if s and self.people.still(s) else None

    def sign_out(self, token):
        with self.store.lock:
            self.store.db.execute('DELETE FROM session WHERE token=?', (self.digest(token),))

    # --------------------------------------------------------------------------------------------- the paging's call log
    def read_calls(self):
        """new lines of the paging program's calls.csv into the database, for MONITOR and the reports; the LOG page does
        not show them, Plasti-Page's own log does. How far we are is kept with them, so none is taken
        twice; a file that was begun anew is read from its top"""
        path = self.cfg['calls_file']
        if not path:
            return
        try:
            with open(path, 'rb') as f:
                x = os.fstat(f.fileno())
                mark = self.store.meta('calls') or {}
                at = mark.get('at', 0) if mark.get('file') == x.st_ino and mark.get('at', 0) <= x.st_size else 0
                if at == x.st_size and mark:
                    return
                f.seek(at)
                text = f.read(1 << 20)
        except OSError as e:
            if str(e) != self.calls_told:
                LOG.warning('the paging program\'s call log can\'t be read (%s): calls are not shown', e)
            self.calls_told = str(e)
            return
        self.calls_told = ''
        text = text[:text.rfind(b'\n') + 1]               # (a line that is being written waits for next time)
        if not text:
            return
        rows, ok = [], ('time', 'board', 'cell', 'press', 'code', 'who', 'message', 'result', 'attempts', 'detail')
        for r in csv.reader(text.decode('utf-8', 'replace').splitlines()):
            if len(r) != len(ok) or r[0] == 'time':
                continue
            r = dict(zip(ok, r))
            try:
                when = time.mktime(time.strptime(r['time'][:19].replace('T', ' '), '%Y-%m-%d %H:%M:%S'))
            except ValueError:
                continue
            if r['result'].startswith('repeat'):
                continue
            press = int(r['press']) if r['press'].isdigit() else None
            rows.append((when, r['board'][:40], press or None, r['who'][:40], r['message'][:300]))
        self.store.calls(rows, {'file': x.st_ino, 'at': at + len(text)})

    # ---------------------------------------------------------------------------------------------------- every night
    def copy(self):
        folder, now = self.cfg['copy_folder'], time.localtime()
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, 'p833_dash_%s.db' % time.strftime('%Y-%m-%d', now))
        self.store.copy_to(path)
        old = sorted(f for f in os.listdir(folder) if re.match(r'p833_dash_\d{4}-\d\d-\d\d\.db\Z', f))
        for f in old[:-max(1, self.cfg['copies'])]:
            os.remove(os.path.join(folder, f))
        return path

    def reports(self):
        """a week's or a month's report is worked out once it is over, one at a time, and kept"""
        now, shifts = time.time(), self.cfg['shifts']
        if now < self.next_report:
            return
        with closing(self.store.reader()) as db:
            keys = R.due(self.store, db, shifts, now)
        if keys:
            R.issue(self.store, shifts, keys[0], now)
            LOG.info('report %s is issued', keys[0])
        else:
            self.next_report = R.next_due(shifts, now)

    def chores(self, stop):
        while not stop.wait(2):
            try:
                self.read_calls()
                self.reports()
                today, clock = time.strftime('%Y-%m-%d'), time.strftime('%H:%M')
                if clock >= self.cfg['copy_at'] and self.store.meta('night') != today:
                    self.store.meta('night', today)
                    gone = self.store.tidy(self.cfg['raw_days'])
                    LOG.info('night: %d old raw messages put away', gone)
                    if self.cfg['copy_folder']:
                        LOG.info('night: the copy is %s', self.copy())
            except Exception:
                LOG.exception('a chore went wrong')


# --------------------------------------------------------------------------------------------------------------- the web
class Handler(BaseHTTPRequestHandler):
    server_version, sys_version = 'P833Dash', ''
    app = None                                            # set in main()
    timeout = 20

    def log_message(self, fmt, *args):                    # (keep the journal quiet)
        pass

    def reply(self, status, data, kind='application/json', headers=None):
        data = data if isinstance(data, bytes) else data.encode('utf-8') if isinstance(data, str) else json.dumps(
            data).encode()
        self.send_response(status)
        for k, v in dict({'Content-Type': kind, 'Content-Length': str(len(data)), 'Cache-Control': 'no-store',
                          'X-Content-Type-Options': 'nosniff', 'X-Frame-Options': 'DENY',
                          'Content-Security-Policy': "default-src 'none'; img-src 'self'; style-src 'self' "
                          "'unsafe-inline'; script-src 'self'; connect-src 'self'; form-action 'self'; "
                          "frame-ancestors 'none'; base-uri 'none'", 'Referrer-Policy': 'same-origin'},
                         **(headers or {})).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def html(self, text, status=200, headers=None):
        self.reply(status, text, 'text/html; charset=utf-8', headers)

    def go(self, where, headers=None):
        self.reply(303, b'', 'text/plain', dict({'Location': where}, **(headers or {})))

    def body(self, most):
        try:
            n = int(self.headers.get('Content-Length', 0))
        except ValueError:
            n = -1
        data = self.rfile.read(n) if 0 <= n <= most else None                 # (SIGN OUT's form has nothing in it)
        self.server.request_read()
        return data if data is not None and len(data) == n else None

    def cookie(self):
        for part in self.headers.get('Cookie', '').split(';'):
            k, _, v = part.strip().partition('=')
            if k == COOKIE:
                return v.strip()
        return ''

    def secure(self):
        return isinstance(self.connection, ssl.SSLSocket)

    def wants_https(self):                                # signing in goes over HTTPS wherever the laptop can
        return self.server.tls is not None and not self.secure()

    def same_site(self):                                  # a form counts only when it comes from our own page
        host = self.headers.get('Host', '')
        for h in ('Origin', 'Referer'):
            v = self.headers.get(h)
            if v:
                return bool(host) and urlsplit(v).netloc == host
        return False

    def do_GET(self):
        self.server.request_read()
        try:
            self.get(urlsplit(self.path))
        except (ConnectionError, socket.timeout, ssl.SSLError):
            raise
        except Exception:
            LOG.exception('error on %s', self.path[:100])
            self.reply(500, 'Something went wrong. It is in the dashboard\'s journal on the laptop.', 'text/plain')

    def get(self, url):
        app, now = self.app, time.time()
        path = url.path
        q = {k: v[0][:200] for k, v in parse_qs(url.query, keep_blank_values=True).items()}
        if path.startswith('/static/'):
            f = app.files.get(path[8:])
            return self.reply(200, f[1], f[0], {'Cache-Control': 'max-age=86400'}) if f else self.lost()
        if path == '/health':
            return self.reply(200, {'ok': True, 'version': VERSION})
        if path in ('/', '/index.html'):
            return self.go('/monitor')
        if path in SIGNED + ('/login',) and self.wants_https():
            host = self.headers.get('Host', '')
            if not re.match(r'[A-Za-z0-9.\-]+(:\d{1,5})?\Z', host):
                return self.reply(400, 'Use https:// for this page.', 'text/plain')
            return self.reply(302, b'', 'text/plain', {'Location': 'https://%s%s' % (host, self.path)})
        token = self.cookie()
        who = app.signed_in(token) if token else None
        if path == '/login':
            target = q.get('next', '/log')
            return self.go(self.safe(target)) if who else self.html(P.login_page(
                app.cfg, now, self.safe(target), '' if app.people.users() or app.people.admin else
                'Nobody can sign in yet: make the accounts on the paging program\'s admin page, under Users.',
                note='Signed out.' if q.get('bye') else ''))
        if path in SIGNED and not who:
            return self.go('/login?' + urlencode({'next': self.path[:500]}))
        with closing(app.store.reader()) as db:
            if path == '/monitor':
                return self.html(P.monitor_page(app.store, db, app.cfg, now))
            if path == '/monitor/live':
                return self.html(P.monitor(app.store, db, app.cfg, now), headers={'X-Dash-Version': VERSION})
            if path == '/machine':
                days = int(q['d']) if q.get('d') in ('1', '7', '30') else 7
                return self.html(P.machine_page(app.store, db, app.cfg, now, q.get('m', ''), who, days))
            if path == '/version':
                return self.html(P.version_page(app.store, db, app.cfg, now, who))
            saved = int(q['saved']) if re.match(r'\d{1,12}\Z', q.get('saved', '')) else None
            if path == '/log':
                return self.html(P.log_page(app.store, db, app.cfg, now, q, who, saved))
            if path == '/audits':
                return self.html(RP.audits_page(app.store, db, app.cfg, now, q, who, saved))
            if path == '/shift':
                return self.html(RP.shift_page(app.store, db, app.cfg, now, q, who))
            if path in ('/reports', '/reports.csv'):
                try:
                    if path == '/reports':
                        return self.html(RP.reports_page(app.store, db, app.cfg, now, q, who))
                    name, text = RP.report_csv(app.store, db, app.cfg, now, q)
                except ValueError:                        # (no such week or month, or it has not begun)
                    return self.lost()
                return self.reply(200, text, 'text/csv; charset=utf-8', {
                    'Content-Disposition': 'attachment; filename="%s"' % name})
        return self.lost()

    def lost(self):
        self.reply(404, 'There is no such page.', 'text/plain')

    @staticmethod
    def safe(target):                                     # after signing in: a page of ours, nothing else
        ok = re.match(r'/[A-Za-z0-9/_.?=&%+-]*\Z', target or '') and not target.startswith(('//', '/login', '/logout'))
        return target if ok else '/log'

    def do_POST(self):
        path = urlsplit(self.path).path
        try:
            if path == '/data':
                return self.data()
            if path in ('/login', '/logout', '/log', '/shift'):
                raw = self.body(40000)
                if raw is None:
                    return self.reply(400, 'That did not arrive whole.', 'text/plain')
                if self.wants_https():
                    return self.reply(403, 'Use https:// for this page.', 'text/plain')
                if not self.same_site():
                    return self.reply(403, 'That form came from another site.', 'text/plain')
                form = {k: v[0] for k, v in parse_qs(raw.decode('utf-8', 'replace'), keep_blank_values=True).items()}
                return getattr(self, 'post_' + path[1:])(form)
            self.body(BODY_MOST)
            return self.lost()
        except (ConnectionError, socket.timeout, ssl.SSLError):
            raise
        except Exception:
            LOG.exception('error on a post to %s', path[:100])
            self.reply(500, 'Something went wrong. It is in the dashboard\'s journal on the laptop.', 'text/plain')

    def data(self):
        """200: taken, and on the disk. 400: it is not a post (sending it again would not help). Anything else: again"""
        app, given = self.app, self.headers.get('X-P833-Key', '')
        raw = self.body(BODY_MOST)
        if not app.key or not hmac.compare_digest(given.encode('utf-8', 'replace'), app.key.encode('utf-8')):
            LOG.warning('refused a post from %s: wrong board key', self.client_address[0])
            return self.reply(403, {'ok': False, 'error': 'wrong key'})
        post = post_of(raw) if raw is not None else None
        if post is None:
            LOG.warning('refused a post from %s: it is not one a board makes', self.client_address[0])
            return self.reply(400, {'ok': False, 'error': 'not a post'})
        app.addresses.add(self.client_address[0])
        new = app.store.take(*post, address=self.client_address[0])
        return self.reply(200, {'ok': True, 'new': new})

    def post_login(self, form):
        app, now, address = self.app, time.time(), self.client_address[0]
        name, password = ' '.join(form.get('name', '').split())[:40], form.get('password', '')[:200]
        target = self.safe(form.get('next', '/log'))
        if app.doors.shut(address, name):
            return self.html(P.login_page(app.cfg, now, target, 'Too many wrong tries. Wait ten minutes.', name), 429)
        who = app.people.check(name, password) if password else None
        if not who:
            app.doors.wrong(address, name, password)
            LOG.warning('wrong password from %s', address)
            return self.html(P.login_page(app.cfg, now, target, 'That name and password don\'t go together.', name), 401)
        LOG.info('signed in from %s: %s', address, who['role'])
        self.go(target, {'Set-Cookie': '%s=%s; Path=/; Max-Age=%d; HttpOnly; SameSite=Lax%s' % (
            COOKIE, app.sign_in(who), SESSION_DAYS * 86400, '; Secure' if self.secure() else '')})

    def post_logout(self, form):
        if self.cookie():
            self.app.sign_out(self.cookie())
        self.go('/login?bye=1', {'Set-Cookie': '%s=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax%s' % (
            COOKIE, '; Secure' if self.secure() else '')})

    def post_log(self, form):
        app, now = self.app, time.time()
        who = app.signed_in(self.cookie()) if self.cookie() else None
        if not who:
            return self.go('/login?next=/log')
        text = self.words(form)
        error, kind, ref, machine = '', form.get('kind', ''), None, form.get('machine') or None
        ready = dict((str(i), t) for i, t in enumerate(P.LABELS)).get(form.get('label', ''))
        if ready:                                         # one of the buttons for a tote label problem
            kind, text, error = 'label', ready, '' if machine else 'Pick the machine first.'
        with closing(app.store.reader()) as db:
            for k in ('fix', 'done', 'about'):            # it is written on another entry
                if form.get(k):
                    kind, ref = 'maint' if k == 'about' else k, self.entry(db, form[k])
                    if ref is None or (ref['kind'] != 'fault' if k == 'about' else ref['kind'] not in P.NOTES):
                        return self.reply(400, 'There is no such entry.', 'text/plain')
                    machine = ref['machine']
                    if k == 'done' and not db.execute(P.OPEN + ' AND e.id=?', (ref['id'],)).fetchone():
                        error = 'That one is closed already.'
            error = error or self.wrong(text)
            if error:
                pass
            elif ref is None and kind not in dict(P.WRITE):
                error = 'Pick a kind.'
            elif machine and machine not in app.store.tables and ref is None:
                error = 'Pick a machine.'
            if error:
                return self.html(P.log_page(app.store, db, app.cfg, now, {}, who, None, error, form), 400)
        name, _, _, day = R.shift_at(app.cfg['shifts'], now)
        n = app.store.write(kind, text, who['name'], machine, ref['id'] if ref else None, bool(form.get('follow')) and
                            kind not in ('fix', 'done'), R.label(name, day) if name or kind == 'shift' else None)
        self.go('/%s?saved=%d' % ('audits' if form.get('back') == 'audits' else 'log', n))

    @staticmethod
    def words(form):                                      # what somebody wrote, without the spaces round it
        return '\n'.join(x.rstrip() for x in form.get('text', '').replace('\r', '').split('\n')).strip()

    @staticmethod
    def wrong(text):                                      # what is wrong with it, or nothing
        if not text:
            return 'There is nothing in it yet.'
        if len(text) > P.MOST:
            return 'That is too long: at most %d letters.' % P.MOST
        return 'There is a sign in it that can\'t be kept.' if any(
            not c.isprintable() and c != '\n' for c in text) else ''

    @staticmethod
    def entry(db, n):                                     # the entry of that number, or None
        return db.execute('SELECT * FROM log WHERE id=?', (int(n),)).fetchone() if (
            re.match(r'[0-9]{1,11}\Z', n)) else None

    def post_shift(self, form):
        """SHIFT NOTE: a shift is signed, its note is read, or the plant's shifts are set"""
        app, now, what = self.app, time.time(), form.get('do', '')
        st, shifts = app.store, app.cfg['shifts']
        who = app.signed_in(self.cookie()) if self.cookie() else None
        if not who:
            return self.go('/login?next=/shift')
        at = float(form['at']) if re.match(r'[0-9]{9,11}\Z', form.get('at', '')) else now
        with closing(st.reader()) as db:
            if what == 'read':
                ref = self.entry(db, form.get('ref', ''))
                if ref is None or ref['kind'] != 'shift':
                    return self.reply(400, 'There is no such note.', 'text/plain')
                if not db.execute("SELECT 1 FROM log WHERE ref=? AND kind='read' AND who=?", (ref['id'], who['name'])
                                  ).fetchone():
                    st.write('read', 'Read.', who['name'], None, ref['id'], False, ref['shift'])
                return self.go('/shift?saved=read')
            if what == 'shifts':
                rows = [(form.get('n%d' % i, '').strip(), form.get('s%d' % i, '')) for i in range(6)]
                try:
                    new = R.in_order([r for r in rows if r[0] or r[1]])
                except ValueError as e:
                    return self.html(RP.shift_page(st, db, app.cfg, now, {}, who, str(e), form), 400)
                if new != shifts:
                    st.meta('shifts', new)
                    app.cfg['shifts'], app.next_report = new, 0
                    st.write('set', 'The plant\'s shifts: %s.' % (', '.join('%s from %s' % (
                        n, RP.time_said(s)) for n, s in new) or 'none, everything goes by the day'), who['name'])
                return self.go('/shift?saved=set')
            text = self.words(form)
            error = 'There is no such button.' if what != 'note' else 'That shift has not begun.' if at > now else (
                self.wrong(text))
            if error:
                return self.html(RP.shift_page(st, db, app.cfg, now, {'at': form.get('at', '')}, who, error, form), 400)
            name, a, b, day = R.shift_at(shifts, at)
            text += '\n\n' + R.signed(R.figures(st, db, shifts, a, b, now))
        n = st.write('shift', text, who['name'], None, None, bool(form.get('follow')), R.label(name, day))
        self.go('/shift?at=%d&saved=%d' % (a, n))


class Server(socketserver.ThreadingMixIn, HTTPServer):
    """a thread a connection, as the paging program does it: at most so many at once and from one address, some kept for
    the boards. The first byte of a connection says whether it is HTTPS, so one port serves both"""
    daemon_threads, allow_reuse_address, request_queue_size = True, True, 64

    def __init__(self, address, app, tls=None):
        self.app, self.tls, self.open, self.waiting = app, tls, {}, 0
        self.room, self._local = threading.Condition(), threading.local()
        super().__init__(address, type('AppHandler', (Handler,), {'app': app}))

    def server_bind(self):                                # (HTTPServer's own asks the network for this PC's name, which
        socketserver.TCPServer.server_bind(self)          # can take a long time where nobody answers)
        self.server_name, self.server_port = self.server_address[:2]

    def _fits(self, ip):
        known = ip in self.app.addresses or ip in ('127.0.0.1', '::1')
        return (sum(self.open.values()) < MAX_CONNECTIONS - (0 if known else KEPT_FOR_BOARDS)
                and self.open.get(ip, 0) < MAX_PER_ADDRESS)

    def process_request(self, request, client_address):
        with self.room:
            wait = not self._fits(client_address[0])
            if wait and self.waiting >= MAX_WAITING:
                return self.shutdown_request(request)
            if wait:
                self.waiting += 1
            else:
                self.open[client_address[0]] = self.open.get(client_address[0], 0) + 1
        threading.Thread(target=self._thread, args=(request, client_address, wait), daemon=True).start()

    def _thread(self, request, client_address, wait):
        ip = client_address[0]
        if wait:
            with self.room:
                ok = self.room.wait_for(lambda: self._fits(ip), SLOT_WAIT_S)
                self.waiting -= 1
                if ok:
                    self.open[ip] = self.open.get(ip, 0) + 1
            if not ok:
                return self.shutdown_request(request)
        try:
            self.process_request_thread(request, client_address)
        finally:
            with self.room:
                self.open[ip] -= 1
                if not self.open[ip]:
                    del self.open[ip]
                self.room.notify_all()

    def handle_error(self, request, client_address):      # a connection that is cut off is nothing special
        if not isinstance(sys.exc_info()[1], (ConnectionError, socket.timeout, ssl.SSLError)):
            LOG.exception('a request from %s failed', client_address[0])

    def request_read(self):
        t = getattr(self._local, 'deadline', None)
        if t:
            t.cancel()

    @staticmethod
    def _cut(box):
        try:
            box[0].shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def finish_request(self, request, client_address):
        box = [request]
        self._local.deadline = t = threading.Timer(REQUEST_DEADLINE_S, self._cut, args=(box,))
        t.daemon = True
        t.start()
        try:
            request.settimeout(Handler.timeout)
            if self.tls is not None and request.recv(1, socket.MSG_PEEK) == b'\x16':
                conn = self.tls.wrap_socket(request, server_side=True, do_handshake_on_connect=False)
                box[0] = conn                             # (the 15 seconds are for the handshake too)
                with closing(conn):
                    conn.do_handshake()
                    self.RequestHandlerClass(conn, client_address, self)
            else:
                self.RequestHandlerClass(request, client_address, self)
        finally:
            t.cancel()


def tls_of(cfg):                                          # the paging program's own certificate, if we may read it
    if not cfg['tls_cert']:
        return None
    try:
        c = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        c.options |= ssl.OP_NO_TLSv1 | ssl.OP_NO_TLSv1_1
        c.load_cert_chain(cfg['tls_cert'], cfg['tls_key'])
        return c
    except (OSError, ssl.SSLError) as e:
        LOG.warning('no HTTPS (%s): the sign-in is not encrypted', e)
        return None


def check(cfg):
    """every page once, with an empty database in a folder of its own: the installer asks for it before it changes
    anything. Nothing listens, and the real database is not opened."""
    who, now = {'name': 'Check', 'role': 'admin'}, time.time()
    with tempfile.TemporaryDirectory(prefix='p833-dash-') as folder:
        app = App(cfg, folder, 'x' * 16, '')
        with closing(app.store.reader()) as db:
            of = (app.store, db, cfg, now)
            made = [P.monitor(*of), P.version_page(*of, who=who), P.log_page(*of, q={}, who=who),
                    P.login_page(cfg, now, '/log'),
                    RP.reports_page(*of, q={}, who=who), RP.audits_page(*of, q={}, who=who),
                    RP.shift_page(*of, q={}, who=who), RP.report_csv(*of, q={})[1]]
            made += [P.machine_page(*of, key=k, days=7, who=who) for k in app.store.tables]
        app.store.db.close()
    LOG.info('Plasti-Dash %s of %s: the settings are good, and %d pages were made', VERSION, DATED, len(made))
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description='Plasti-Dash, the P833 maintenance dashboard')
    p.add_argument('--config', default='')
    p.add_argument('--state-dir', default=os.environ.get('STATE_DIRECTORY', '/var/lib/p833-dash'))
    p.add_argument('--copy', action='store_true', help='make tonight\'s copy now, then stop')
    p.add_argument('--check', action='store_true', help='read the settings, make every page once, then stop')
    a = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, stream=sys.stdout, format='%(levelname)s %(message)s')
    cfg = load_config(a.config)
    if a.check:
        return check(cfg)
    os.makedirs(a.state_dir, exist_ok=True)
    app = App(cfg, a.state_dir, os.environ.pop('P833_BOARD_KEY', '').strip(),
              os.environ.pop('P833_ADMIN_PASSWORD', '').strip())
    if a.copy:
        LOG.info('the copy is %s', app.copy())
        return 0
    if not app.key:
        LOG.error('P833_BOARD_KEY is not set: the boards\' posts are REFUSED')
    srv = Server((cfg['listen'], cfg['port']), app, tls_of(cfg))
    threading.Thread(target=app.chores, args=(threading.Event(),), daemon=True).start()
    LOG.info('Plasti-Dash %s of %s listens on %s:%d%s', VERSION, DATED, cfg['listen'], srv.server_address[1],
             ', HTTPS for the sign-in' if srv.tls else '')
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == '__main__':
    sys.exit(main())
