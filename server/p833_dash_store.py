"""The dashboard's database, and what the boards' messages do to it. By Ethan Brady & Ryan Raikes, 23 Dec 2026.

One SQLite file on the paging laptop: every entry numbered and searchable, each machine's audit log in the PLC's own
words, and many machines reporting at once.

How it keeps from losing or doubling anything:
  - A board's post is taken whole or not at all (one transaction), and only then answered. No answer: it sends it again.
  - Every message has the board's own number. One that is here already is passed over, so sending again is safe.
  - One writer at a time. The pages read beside it.
  - A saved entry of a person can't be changed and no entry can be deleted: the database itself refuses. A correction, or
    a follow-up that is done, is a new entry that points at the old one.

What a machine is doing is worked out at the moment each message was SAID, not when it came in, so an hour of messages a
board kept while the Wi-Fi was out lands in the right hour. A machine nothing is heard from is NO SIGNAL after 3 minutes,
and after an hour INACTIVE since it was last heard: so is one that got unplugged. Python's own library only, 3.6 or
newer; SQLite 3.24 or newer.
"""
import json
import os
import re
import sqlite3
import threading
import time

import p833_dash_floor as F
import p833_dash_wire as W

QUIET_S = 180                                             # nothing from a PLC for this long: NO SIGNAL (it says
#                                                           something once a minute, whatever else is going on)
RUN_TAIL_S = 180                                          # the PLC says "running" until this long after the last step
IDLE_S = 3600                                             # and "inactive" after this long without one. Nothing heard
#                                                           for as long is INACTIVE too (alarm number 0: UNPLUGGED)
UNPLUGGED = 0
DATA_IN = 1                                               # a board's input: the call for help and the data on one wire
TAKEN_OVER_S = 600                                        # another board may speak for a machine once its own was quiet
QUARTER_S = 900                                           # parts are counted by the quarter hour
STATUSES = ('RUNNING', 'WAITING', 'FAULT', 'RED RABBIT', 'MANUAL', 'AUDIT LATE', 'INACTIVE', 'NO SIGNAL')
PEOPLE = ('maint', 'turnover', 'shift', 'label', 'done', 'fix', 'read', 'set')     # the kinds of entry a person writes
PLACES = 20                                               # on a machine's list of supervisors
CHANGED_HANDS = (14, 15, 17)                              # a log line: added, renamed, removed. (16 is a new code)
KEPT = ((12, 'b_pillar', 'B Pillar Upper'), (13, 'c_pillar_lh', 'C-Pillar Upper LH'),
        (14, 'c_pillar_rh', 'C-Pillar Upper RH'))         # their numbers are kept: no program says them yet
OF_CLASS = {'down': 'fault', 'stop': 'fault', 'audit': 'late', 'note': 'notice', 'step': 'notice'}

SCHEMA = '''
CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE board(id TEXT PRIMARY KEY, boot TEXT, address TEXT, fw TEXT, first REAL, seen REAL, up INTEGER,
                   rssi INTEGER, waiting INTEGER, lost INTEGER, bad INTEGER);
CREATE TABLE raw(board TEXT, boot TEXT, seq INTEGER, pin INTEGER, at REAL, digits TEXT,
                 PRIMARY KEY(board, boot, seq)) WITHOUT ROWID;
CREATE INDEX raw_at ON raw(at);
CREATE TABLE stream(src TEXT PRIMARY KEY, board TEXT, pin INTEGER, machine TEXT, sure INTEGER, first REAL, heard REAL,
                    junk INTEGER, memo TEXT);
CREATE TABLE log(id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, machine TEXT, press INTEGER, kind TEXT NOT NULL,
                 n INTEGER, a INTEGER, b INTEGER, until REAL, who TEXT, text TEXT NOT NULL, src TEXT, wire TEXT,
                 ok INTEGER NOT NULL DEFAULT 1, ref INTEGER, follow INTEGER NOT NULL DEFAULT 0, shift TEXT);
CREATE INDEX log_at ON log(at);
CREATE INDEX log_machine ON log(machine, at);
CREATE INDEX log_kind ON log(kind, at);
CREATE INDEX log_ref ON log(ref) WHERE ref IS NOT NULL;
CREATE INDEX log_follow ON log(at) WHERE follow = 1;
CREATE INDEX log_wire ON log(machine, wire) WHERE wire IS NOT NULL;
CREATE INDEX log_open ON log(machine, n) WHERE until IS NULL AND kind IN ('fault', 'late', 'notice');
CREATE TABLE shown(id INTEGER PRIMARY KEY, machine TEXT, src TEXT, press INTEGER, status TEXT NOT NULL, n INTEGER,
                   since REAL NOT NULL, until REAL);
CREATE INDEX shown_machine ON shown(machine, since);
CREATE INDEX shown_src ON shown(src, since);
CREATE INDEX shown_until ON shown(until);
CREATE TABLE part(machine TEXT, quarter INTEGER, press INTEGER, src TEXT, good INTEGER, reject INTEGER,
                  PRIMARY KEY(machine, quarter, press, src)) WITHOUT ROWID;
CREATE INDEX part_quarter ON part(quarter);
CREATE TABLE name(machine TEXT, src TEXT, place INTEGER, at REAL, name TEXT);
CREATE INDEX name_place ON name(machine, place, at);
CREATE TABLE session(token TEXT PRIMARY KEY, name TEXT, role TEXT, kind TEXT, account TEXT, mark TEXT, created REAL,
                     seen REAL);
CREATE TRIGGER kept_all BEFORE DELETE ON log BEGIN SELECT RAISE(ABORT, 'no entry is ever deleted'); END;
'''
SECOND = '''
DROP TRIGGER IF EXISTS kept_by_people;
CREATE TRIGGER kept_by_people BEFORE UPDATE ON log
WHEN OLD.kind IN ('maint', 'turnover', 'shift', 'label', 'done', 'fix', 'read', 'set')
BEGIN SELECT RAISE(ABORT, 'a saved entry cannot be changed'); END;
CREATE TABLE report(id TEXT PRIMARY KEY, issued REAL NOT NULL, data TEXT NOT NULL);
CREATE TRIGGER issued_kept BEFORE UPDATE ON report BEGIN SELECT RAISE(ABORT, 'an issued report stays'); END;
CREATE TRIGGER issued_all BEFORE DELETE ON report BEGIN SELECT RAISE(ABORT, 'an issued report stays'); END;
CREATE INDEX shown_open ON shown(src) WHERE until IS NULL;
CREATE INDEX log_on ON log(src, n) WHERE until IS NULL AND kind IN ('fault', 'late', 'notice');
CREATE INDEX log_unknown ON log(machine) WHERE ok = 0;
'''
STEPS = (SCHEMA, SECOND)                                  # what makes each version of the database out of the one before
VERSION = len(STEPS)


def load_tables(folder):
    """the machines' lists, made out of their PLC and HMI files (../plc/make_tables.py): {key: table}"""
    out = {}
    for f in sorted(os.listdir(folder)):
        if f.endswith('.json'):
            with open(os.path.join(folder, f), encoding='utf-8') as h:
                t = json.load(h)
            t['alarms'] = {int(n): tuple(x) for n, x in t['alarms'].items()}
            out[f[:-5]] = t
    ids = [t['id'] for t in out.values()]
    if len(set(ids)) != len(ids):
        raise ValueError('two tables in %s have the same program number' % folder)
    for n, key, name in KEPT:
        if n not in ids:
            out[key] = {'id': n, 'name': name, 'plc': None, 'hmi': None, 'sides': False, 'counts_rejects': False,
                        'words': {}, 'alarms': {}}
    return out


def midnight(now):
    y, m, d = time.localtime(now)[:3]
    return time.mktime((y, m, d, 0, 0, 0, 0, 0, -1))


def when(f, at):
    """a log line has the day of the month, the hour and the minute: the latest such time up to the moment it was said
    (12 hours of grace: a PLC's clock may be ahead)"""
    y, m = time.localtime(at)[:2]
    for _ in range(14):
        if f['day']:
            t = time.mktime((y, m, f['day'], f['hour'], f['minute'], 0, 0, 0, -1))
            if t <= at + 43200 and time.localtime(t).tm_mday == f['day']:
                return t
        else:                                             # the PLC's clock was not set
            return at
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    return at


def names_at(names, t):
    """a machine's names (Store.names) at a time: ({place: name} then, {place: the one who was there before})"""
    now, old = {}, {}
    for place, rows in names.items():
        for at, name in rows:
            if at > t:
                break
            old[place], now[place] = now.get(place) or old.get(place, ''), name
    return now, old


class Stream:                                             # one input of one board: one machine's messages
    def __init__(self, board, pin, machine, sure, first, junk=0, memo=None):
        self.board, self.pin, self.src = board, pin, '%s/%d' % (board, pin)
        self.machine, self.sure, self.first, self.junk = machine, sure, first, junk
        self.cell = F.Cell()
        if memo:
            m = json.loads(memo)
            c = self.cell
            c.program, c.version, c.press, c.state, c.heard, c.turn = (
                m['program'], m['version'], m['press'], m['state'], m['heard'], m['turn'])
            c.on = {int(k): v for k, v in m['on'].items()}
            c.total = {int(k): tuple(v) for k, v in m['total'].items()}

    def memo(self):
        c = self.cell
        return json.dumps({k: getattr(c, k) for k in ('program', 'version', 'press', 'state', 'heard', 'turn', 'on',
                                                      'total')})


class Store:
    def __init__(self, path, tables, boards=None, clock=time.time):
        """boards: {'RSP_LH': 'rsp_lh', 'NAME/2': ...}, only for a board whose name does not say its machine"""
        self.path, self.tables, self.clock = path, tables, clock
        self.by_id = {t['id']: k for k, t in tables.items()}
        self.named = {}
        for k, t in tables.items():
            self.named[k] = self.named[self._plain(t['name'])] = k
        self.named.update({self._plain(b): k for b, k in (boards or {}).items() if k in tables})
        self.lock = threading.RLock()
        self.taken = 0                                    # messages since the program started
        self.db = self._connect()
        self.db.execute('PRAGMA journal_mode=WAL')
        have = self.db.execute('PRAGMA user_version').fetchone()[0]
        if have > VERSION:
            raise ValueError('%s was written by a newer version of this program (%d, not %d)' % (path, have, VERSION))
        for n in range(have, VERSION):                    # (a new one gets all of them, an older one what it lacks)
            self.db.executescript('BEGIN IMMEDIATE;%sPRAGMA user_version=%d; COMMIT;' % (STEPS[n], n + 1))
        os.chmod(path, 0o600)
        self.streams, self.dirty, self.now = {}, set(), clock()
        self._load()

    @staticmethod
    def _plain(name):
        return re.sub('[^a-z0-9/]+', '_', name.lower()).strip('_')

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=20, isolation_level=None, check_same_thread=False)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA synchronous=FULL')             # a board forgets a message once we said we have it
        return db

    def reader(self):
        """a connection for one page. It sees one moment of the database, and can write nothing"""
        db = self._connect()
        db.execute('PRAGMA query_only=1')
        db.execute('BEGIN')
        return db

    def _load(self):
        self.streams, self.dirty = {}, set()
        for r in self.db.execute('SELECT * FROM stream'):
            self.streams[r['src']] = Stream(r['board'], r['pin'], r['machine'], r['sure'], r['first'], r['junk'],
                                            r['memo'])

    # ------------------------------------------------------------------------------------------------- a board's post
    def take(self, board, boot, msgs, info, address='', now=None):
        """msgs: [(number, input, digits, how many ms ago)]. How many of them were new. All of them are kept, or none."""
        now = self.clock() if now is None else now
        with self.lock:
            db, new, self.now = self.db, 0, now
            db.execute('BEGIN IMMEDIATE')
            try:
                for seq, pin, digits, ago in msgs:
                    at = now - ago / 1000.0
                    if db.execute('INSERT OR IGNORE INTO raw VALUES(?,?,?,?,?,?)',
                                  (board, boot, seq, pin, at, digits)).rowcount:
                        new += 1
                        self._message(board, pin, digits, at)
                for s in self.dirty:
                    db.execute('INSERT INTO stream VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(src) DO UPDATE SET '
                               'machine=excluded.machine, sure=excluded.sure, heard=excluded.heard, '
                               'junk=excluded.junk, memo=excluded.memo',
                               (s.src, s.board, s.pin, s.machine, s.sure, s.first, s.cell.heard, s.junk, s.memo()))
                db.execute('INSERT INTO board VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET '
                           'boot=excluded.boot, address=excluded.address, fw=excluded.fw, seen=excluded.seen, '
                           'up=excluded.up, rssi=excluded.rssi, waiting=excluded.waiting, lost=excluded.lost, '
                           'bad=excluded.bad', (board, boot, address, info['fw'], now, now, info['up'], info['rssi'],
                                                max(0, info['waiting'] - len(msgs)), info['lost'], info['bad']))
                db.execute('COMMIT')
                self.dirty = set()
            except Exception:
                if db.in_transaction:
                    db.execute('ROLLBACK')
                self._load()                              # what we know is what is written, nothing more
                raise
            self.taken += new
            return new

    def _message(self, board, pin, digits, at):
        s = self.streams.get('%s/%d' % (board, pin))
        if s is None:
            s = Stream(board, pin, self._by_name(board, pin), 0, at)
            self.streams[s.src] = s
        self.dirty.add(s)
        m = W.read(digits)
        if m is None:                                     # the check digits fit, but it says nothing a PLC would say
            s.junk += 1
            return
        last = s.cell.heard
        if last is not None:
            if last > self.now + 60:                         # this laptop's clock was put back
                last = at
            at = max(at, last)                            # they come in the order they were said
            if at - last > QUIET_S:
                self._quiet(s, last, at)
        for c in s.cell.take(m, at):
            getattr(self, '_' + c[0])(s, at, digits, *c[1:])
        self._status(s, at)

    # ----------------------------------------------------------------------------------------------- which machine it is
    def _by_name(self, board, pin):
        key = self.named.get(self._plain('%s/%d' % (board, pin))) or (
            self.named.get(self._plain(board)) if pin == DATA_IN else None)
        return key if key and not self._spoken_for(key, None) else '%s/%d' % (board, pin)

    def _spoken_for(self, machine, me):                   # another board that speaks for this machine now
        for s in self.streams.values():
            if s is not me and s.machine == machine and (s.cell.heard or 0) > self.now - TAKEN_OVER_S:
                return s
        return None

    def _program(self, s, at, digits, n):
        machine = self.by_id.get(n, 'program %d' % n)
        if self._spoken_for(machine, s):                  # two boards say they are the same machine: both can't be
            machine = s.src                               # (VERSION INFO says so)
        if machine != s.machine:
            self._leave(machine, s, at)
            old, s.machine = s.machine, machine
            if not s.sure:                                # what it said before it told us its name
                for t in ('log', 'shown', 'name'):
                    self.db.execute('UPDATE %s SET machine=? WHERE machine=? AND src=?' % t, (machine, old, s.src))
                for r in self.db.execute('SELECT * FROM part WHERE machine=? AND src=?', (old, s.src)).fetchall():
                    self._count(s, r['quarter'], r['press'], r['good'], r['reject'])
                self.db.execute('DELETE FROM part WHERE machine=? AND src=?', (old, s.src))
        s.sure = 1
        self._retell(s.machine)

    def _leave(self, machine, s, at):                     # another board spoke for this machine until now
        for o in self.streams.values():
            if o is not s and o.machine == machine:
                self._close(o, o.cell.heard or at)
                o.machine, o.sure = o.src, 0
                self.dirty.add(o)

    def _close(self, s, at):
        self.db.execute("UPDATE log SET until=max(at, ?) WHERE src=? AND until IS NULL AND kind IN "
                        "('fault', 'late', 'notice')", (at, s.src))
        self.db.execute('UPDATE shown SET until=max(since, ?) WHERE src=? AND until IS NULL', (at, s.src))

    # --------------------------------------------------------------------------------------------- what each change does
    def _add(self, s, at, kind, text, **more):
        more = dict({'at': at, 'machine': s.machine, 'press': s.cell.press, 'kind': kind, 'text': text, 'src': s.src},
                    **more)
        return self.db.execute('INSERT INTO log(%s) VALUES(%s)' % (','.join(more), ','.join('?' * len(more))),
                               tuple(more.values())).lastrowid

    def alarm(self, machine, n):                          # (its class, English, Spanish, do we know it)
        t = self.tables.get(machine)
        if t and n in t['alarms']:
            return tuple(t['alarms'][n]) + (1,)
        return 'stop', 'Alarm %d: not in the list on this laptop' % n, 'Alarma %d: no est\u00e1 en la lista' % n, 0

    def _start(self, s, at, digits):
        self._add(s, at, 'start', 'The PLC program started: power-up, a download, or set to Run')

    def _on(self, s, at, digits, n):
        k, en, _, known = self.alarm(s.machine, n)
        self._add(s, at, OF_CLASS[k], en, n=n, ok=known)

    def _off(self, s, at, digits, n):
        self.db.execute("UPDATE log SET until=max(at, ?) WHERE src=? AND n=? AND until IS NULL AND kind IN "
                        "('fault', 'late', 'notice')", (at, s.src, n))

    def _state(self, s, at, digits, bits):
        pass                                              # _status looks at it, after every message

    def _count(self, s, quarter, press, good, reject):
        self.db.execute('INSERT INTO part VALUES(?,?,?,?,?,?) ON CONFLICT(machine, quarter, press, src) DO UPDATE SET '
                        'good=good+excluded.good, reject=reject+excluded.reject',
                        (s.machine, quarter, press, s.src, good, reject))

    def _good(self, s, at, digits, n):
        self._count(s, int(at // QUARTER_S), s.cell.press or 0, n, 0)

    def _reject(self, s, at, digits, n):
        self._count(s, int(at // QUARTER_S), s.cell.press or 0, 0, n)

    def _tote(self, s, at, digits, n, side):
        t = self.tables.get(s.machine) or {}
        self._add(s, at, 'tote', 'Full tote%s: %d parts' % (('', ' RH')[side] if not t.get('sides') else
                                                            (' LH', ' RH')[side], n), n=n, a=side)

    def _version(self, s, at, digits, v):
        was = self.db.execute("SELECT text FROM log WHERE machine=? AND kind='version' ORDER BY id DESC LIMIT 1",
                              (s.machine,)).fetchone()
        text = 'PLC program ' + v
        if not was or was['text'].split(' (')[0] != text:
            self._add(s, at, 'version', text + (' (was %s)' % was['text'].split()[2] if was else ''))

    def _press(self, s, at, digits, n):
        was = self.db.execute("SELECT n FROM log WHERE machine=? AND kind='press' ORDER BY id DESC LIMIT 1",
                              (s.machine,)).fetchone()
        if not was or was['n'] != n:
            self._add(s, at, 'press', 'Press number %d' % n + (' (was %d)' % was['n'] if was else ''), n=n, press=n)

    def _tell(self, machine, f, names, t):
        """a line of the PLC's log in its own words: (who, what, do we have its words). The PLC only says the place on
        its list; the names are typed here, and a place without one is "Supervisor 3" """
        words = (self.tables.get(machine) or {}).get('words')
        if not words:
            return '', 'A line of the audit log (this laptop does not have the machine\'s words yet)', 0
        now, old = names_at(names, t)
        self_ = f['event'] in CHANGED_HANDS and f['who'] == f['b']            # (somebody took themselves off the list)
        return W.who(f, words, now, old if self_ else None), W.what(f, words, now, old), 1

    def _line(self, s, at, digits, f):
        if f['event'] == W.CALL:                          # a call for help is Plasti-Page's
            return
        if self.db.execute('SELECT 1 FROM log WHERE machine=? AND wire=?', (s.machine, digits)).fetchone():
            return                                        # we have it: the PLC says its last 50 lines again every shift,
#                                                           for months if nobody is at it. (Its number, its minute and
#                                                           what it says are all in the digits: no other line has them)
        t = when(f, at)
        if f['event'] in CHANGED_HANDS and 1 <= f['b'] <= PLACES:             # whoever is there now, nobody typed it yet
            self.db.execute("INSERT INTO name VALUES(?,?,?,?,'')", (s.machine, s.src, f['b'], t))
        who, what, known = self._tell(s.machine, f, self.names(s.machine), t)
        self._add(s, at if abs(at - t) < 5400 else t, 'line', what, who=who, n=f['event'], a=f['a'], b=f['b'],
                  wire=digits, ok=known)

    def _retell(self, machine, all_=False):
        """what was told without the machine's words, or its log lines all of them: a name on its list is another"""
        names = self.names(machine)
        for r in self.db.execute('SELECT * FROM log WHERE machine=? AND ' + ("kind='line'" if all_ else 'ok=0'),
                                 (machine,)).fetchall():
            if r['kind'] == 'line':
                f = W.read(r['wire'])
                new = self._tell(machine, f, names, when(f, r['at']))
                if new != (r['who'], r['text'], r['ok']):
                    self.db.execute('UPDATE log SET who=?, text=?, ok=? WHERE id=?', new + (r['id'],))
            elif r['n'] is not None:
                k, en, _, known = self.alarm(machine, r['n'])
                if known:
                    self.db.execute('UPDATE log SET kind=?, text=?, ok=1 WHERE id=?', (OF_CLASS[k], en, r['id']))

    # ----------------------------------------------------------------------------------------- what the machine is doing
    def status(self, s):
        """(status, the alarm's number that makes it so), or None as long as the PLC has not said its state"""
        c, mode, late = s.cell, F.modes(s.cell.state), None
        for n in sorted(c.on, key=lambda n: (c.on[n][0], n)):
            k = self.alarm(s.machine, n)[0]
            if k == 'down' or k == 'stop' and not mode['rabbit']:
                return 'FAULT', n
            if k == 'audit' and late is None:
                late = n
        if c.state is None:
            return None
        for word, so in (('RED RABBIT', mode['rabbit']), ('MANUAL', mode['manual']), ('AUDIT LATE', late),
                         ('INACTIVE', mode['inactive']), ('RUNNING', mode['running'])):
            if so:
                return word, late if word == 'AUDIT LATE' else None
        return 'WAITING', None

    def _status(self, s, at):
        now = self.status(s)
        was = self.db.execute('SELECT * FROM shown WHERE src=? AND until IS NULL', (s.src,)).fetchone()
        if now is None or was and (was['status'], was['n'], was['press']) == now + (s.cell.press,):
            return                                        # (the first alarm cleared and a second is on: that one's now)
        since = at
        if was:
            if (was['status'], now[0]) == ('RUNNING', 'WAITING') and F.modes(s.cell.state)['auto']:
                since = max(was['since'], at - RUN_TAIL_S)                    # it stopped when it made its last step
            if (was['status'], now[0]) == ('WAITING', 'INACTIVE'):
                since = max(was['since'], at - IDLE_S)                        # the hour before counts as inactive too
                if since - was['since'] < 120:
                    since = was['since']
            if since <= was['since']:
                self.db.execute('DELETE FROM shown WHERE id=?', (was['id'],))
            else:
                self.db.execute('UPDATE shown SET until=? WHERE id=?', (since, was['id']))
        self.db.execute('INSERT INTO shown(machine, src, press, status, n, since) VALUES(?,?,?,?,?,?)',
                        (s.machine, s.src, s.cell.press, now[0], now[1], since))

    def _quiet(self, s, last, at):                        # nothing came for a while: we do not know what it did
        self.db.execute('UPDATE shown SET until=max(since, ?) WHERE src=? AND until IS NULL', (last, s.src))
        self.db.execute('INSERT INTO shown(machine, src, press, status, n, since, until) VALUES(?,?,?,?,?,?,?)',
                        (s.machine, s.src, s.cell.press) + silence(at - last) + (last, at))

    # ------------------------------------------------------------------------------------------------ what people write
    def write(self, kind, text, who, machine=None, ref=None, follow=False, shift=None, at=None):
        """an entry of a person: its serial number"""
        if kind not in PEOPLE:
            raise ValueError(kind)
        with self.lock:
            press = None
            for s in self.streams.values():
                if machine and s.machine == machine:
                    press = s.cell.press
            return self.db.execute(
                'INSERT INTO log(at, machine, press, kind, who, text, ref, follow, shift) VALUES(?,?,?,?,?,?,?,?,?)',
                (self.clock() if at is None else at, machine, press, kind, who, text, ref, int(follow), shift)
            ).lastrowid

    def names(self, machine, db=None):
        """what is known of the names on a machine's list of supervisors: {place: [(from when, name)]}. A place whose
        last name is '' has nobody typed yet since the PLC said that it changed hands"""
        out = {}
        for r in (db or self.db).execute('SELECT place, at, name FROM name WHERE machine=? ORDER BY at, rowid',
                                         (machine,)):
            out.setdefault(r['place'], []).append((r['at'], r['name']))
        return out

    def type_names(self, machine, typed, who, at=None):
        """{place: name}, as somebody read them off the machine's own list; '' is nobody. A name counts for all its place
        did since the PLC last said it changed hands, or ever: so a wrong letter is put right in the old lines too. The
        number of the entry that says who typed what, or None: nothing was new"""
        with self.lock:
            self.db.execute('BEGIN IMMEDIATE')
            try:
                said, n = [], None
                for place, name in sorted(typed.items()):
                    r = self.db.execute('SELECT rowid, name FROM name WHERE machine=? AND place=? ORDER BY at DESC, '
                                        'rowid DESC LIMIT 1', (machine, place)).fetchone()
                    was = r['name'] if r else ''
                    if name == was:
                        continue
                    if r:
                        self.db.execute('UPDATE name SET name=? WHERE rowid=?', (name, r['rowid']))
                    else:
                        self.db.execute("INSERT INTO name VALUES(?,'typed',?,0,?)", (machine, place, name))
                    said.append('%d %s%s' % (place, name or 'nobody', ' (was %s)' % was if was else ''))
                if said:
                    n = self.write('set', 'The names on its list of supervisors: %s.' % ', '.join(said), who, machine,
                                   at=at)
                    self._retell(machine, True)
                self.db.execute('COMMIT')
                return n
            except Exception:
                self.db.execute('ROLLBACK')
                raise

    def meta(self, key, value=None):
        with self.lock:
            if value is not None:
                self.db.execute('INSERT INTO meta VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                                (key, json.dumps(value)))
                return value
            r = self.db.execute('SELECT value FROM meta WHERE key=?', (key,)).fetchone()
            return json.loads(r['value']) if r else None

    def tidy(self, days):                                 # the messages as they came: kept a while, to look into a fault
        with self.lock:
            return self.db.execute('DELETE FROM raw WHERE at<?', (self.clock() - days * 86400,)).rowcount

    def copy_to(self, path):
        """a copy of the whole database in one file, checked. Nothing is written meanwhile: the boards send again"""
        part = path + '.part'
        for end in ('', '-wal', '-shm'):
            if os.path.exists(part + end):
                os.remove(part + end)
        with self.lock:
            self.db.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchall()
            for end in ('', '-wal'):                      # (what a page being read kept from the main file is in -wal)
                if os.path.exists(self.path + end):
                    with open(self.path + end, 'rb') as a, open(part + end, 'wb') as b:
                        for x in iter(lambda: a.read(1 << 20), b''):
                            b.write(x)
        db = sqlite3.connect(part, isolation_level=None)
        try:
            db.execute('PRAGMA journal_mode=DELETE').fetchall()
            good = db.execute('PRAGMA quick_check').fetchone()[0]
        finally:
            db.close()
        if good != 'ok':
            raise ValueError('the copy is not good: ' + good)
        os.replace(part, path)


# ------------------------------------------------------------------------------------------------ what the pages ask for
def silence(s):                                           # (status, n) of a machine nothing is heard from for so long
    return ('INACTIVE', UNPLUGGED) if s >= IDLE_S else ('NO SIGNAL', None)


def spans(db, start, now, machine=None):
    """what every machine did from start to now: rows (machine, press, status, n, since, until), each cut to that time.
    A machine nothing is heard from stops being what it was when it was last heard"""
    one = ' AND +machine = ?' if machine else ''          # (both halves by their end: a year of rows stays unread)
    q = ('SELECT w.machine, w.press, w.status, w.n, max(w.since, ?) since, w.until, s.heard FROM ('
         'SELECT * FROM shown WHERE until > ? AND since < ?%s UNION ALL '
         'SELECT * FROM shown WHERE until IS NULL AND since < ?%s) w '
         'LEFT JOIN stream s ON s.src = w.src ORDER BY w.machine, w.since' % (one, one))
    out, m = [], [machine] if machine else []
    for r in db.execute(q, [start, start, now] + m + [now] + m):
        end = r['until']
        if end is None:
            end = now
            if r['heard'] is not None and now - r['heard'] > QUIET_S:
                end = max(r['since'], r['heard'])
                out.append((r['machine'], r['press']) + silence(now - r['heard']) + (end, now))
        end = min(end, now)
        if end > r['since']:
            out.append((r['machine'], r['press'], r['status'], r['n'], r['since'], end))
    return out


def last_shown(db, src):
    """the last thing a machine did, and since when it does that: a machine that is down is down since its first alarm,
    whichever alarm holds it now. (the row, since), or (None, None)"""
    row = since = None
    for r in db.execute('SELECT * FROM shown WHERE src=? ORDER BY since DESC, id DESC', (src,)):
        if row is None:
            row = r
        elif r['status'] != row['status'] or r['until'] != since:
            break
        since = r['since']
    return row, since


def seconds(rows):                                        # {machine: {status: seconds}}
    out = {}
    for m, _, status, _, a, b in rows:
        d = out.setdefault(m, dict.fromkeys(STATUSES, 0.0))
        d[status] += b - a
    return out


def share(d):
    """run time, in percent of the time it was there to run: idle hours and time we know nothing of are not counted"""
    whole = sum(d.values()) - d['INACTIVE'] - d['NO SIGNAL']
    return round(100 * d['RUNNING'] / whole) if whole >= 60 else None


def parts(db, start, now):                                # {machine: (good, rejects)}
    return {r[0]: (r[1], r[2]) for r in db.execute(
        'SELECT machine, sum(good), sum(reject) FROM part WHERE quarter >= ? AND quarter <= ? GROUP BY machine',
        (int(start // QUARTER_S), int(now // QUARTER_S)))}


def costliest(rows, most=None):
    """the faults that cost the most: [(machine, alarm's number, seconds, how often)]. Of two that are on at once the
    first one has the time, until it clears"""
    d = {}
    for m, _, status, n, a, b in rows:
        if status == 'FAULT':
            x = d.setdefault((m, n), [0.0, 0])
            x[0], x[1] = x[0] + b - a, x[1] + 1
    out = sorted(((m, n, s, c) for (m, n), (s, c) in d.items()), key=lambda x: -x[2])
    return out[:most]
