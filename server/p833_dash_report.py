"""The dashboard's figures over time: the plant's shifts, weeks and months; who did which audit and how late; and the
weekly and the monthly report, kept as they were issued.

By Ethan Brady & Ryan Raikes, 23 Dec 2026. The worst problem presses by week and by month, and whether the audits and the
Red Rabbits are done on time. The pages are drawn from these figures in p833_dash_report_pages.py. Python's own library
only, 3.6 or newer.
"""
import datetime
import json
import re
import time
from bisect import bisect_right

import p833_dash_store as S
import p833_dash_wire as W

RABBIT_MIN = 15                                           # a Red Rabbit is due right after its audit: later is late
ISSUE_S = 300                                             # a report is issued so long after its time is over
WEEKS, MONTH_WEEKS = 13, 8                                # the small bars of a week's and of a month's report
FIX_DAYS, FIX_LEAST = 28, 7                               # did the fix work: so far back, and at least so long after
SAME_DEADLINE_S = 12 * 3600                               # two audits for one deadline are closer together than this
MARGIN_S = 4 * 86400                                      # a hold can last over a weekend: look so far beyond the edges
NOTE_FROM_S, NOTE_UNTIL_S = 3600, 7200                    # a shift's note is asked for: before its end, after its end
DAY = datetime.timedelta(1)
BLOCKS = [['12 AM to 6 AM', '00:00'], ['6 AM to noon', '06:00'], ['Noon to 6 PM', '12:00'], ['6 PM to 12 AM', '18:00']]


# ------------------------------------------------------------------------------------------- shifts, days, weeks, months
def minute(text):                                         # '06:00' as minutes
    h, m = text.split(':')
    return int(h) * 60 + int(m)


def in_order(shifts):
    """the plant's shifts, [[name, 'HH:MM']], one after the other as they run; the first on the list stays the first and
    starts the plant's day. A ValueError says what is wrong with them"""
    rows = []
    for name, start in shifts:
        name = ' '.join(str(name).split())
        if not name or len(name) > 20 or not name.isprintable():
            raise ValueError('A shift needs a name, at most 20 letters.')
        if not re.match(r'([01]?\d|2[0-3]):[0-5]\d\Z', str(start)):
            raise ValueError('%s needs the time it starts at.' % name)
        rows.append([name, minute(start)])
    if len({n.lower() for n, _ in rows}) < len(rows):
        raise ValueError('Two shifts have the same name.')
    if len({m for _, m in rows}) < len(rows):
        raise ValueError('Two shifts start at the same time.')
    first = rows[0][1] if rows else 0
    return [[n, '%02d:%02d' % divmod(m, 60)] for n, m in sorted(rows, key=lambda r: (r[1] - first) % 1440)]


def at(day, m):                                           # a day and its minutes as a time
    return time.mktime((day.year, day.month, day.day, m // 60, m % 60, 0, 0, 0, -1))


def begins(shifts, day):                                  # the plant's day. (A first shift that starts after noon starts
    m = minute(shifts[0][1]) if shifts else 0             # it the evening before)
    return at(day - DAY if m >= 720 else day, m)


def turns(shifts, day):
    """the shifts of one day of the plant, [(name, from, to)]. Without any: the whole day, under no name"""
    if not shifts:
        return [('', begins(shifts, day), begins(shifts, day + DAY))]
    first = minute(shifts[0][1])
    base = day - DAY if first >= 720 else day
    t = [(n, at(base if minute(x) >= first else base + DAY, minute(x))) for n, x in shifts]
    return [(n, a, b) for (n, a), (_, b) in zip(t, t[1:] + [('', begins(shifts, day + DAY))])]


def shift_at(shifts, t):
    """the shift that runs at a time: (its name, from, to, the plant's day)"""
    day = datetime.date(*time.localtime(t)[:3]) + DAY
    while begins(shifts, day) > t:
        day -= DAY
    for name, a, b in turns(shifts, day):
        if t < b:
            break
    return name, a, b, day


def label(name, day):                                     # a shift as the log keeps it: '2026-12-23 1st shift'
    return ('%s %s' % (day.isoformat(), name)).strip()


def unsigned(db, shifts, now):
    """the shift whose note should be in by now and is not: (its name, when it began, is it over). None: there is none.
    A shift in which no machine ran needs no note"""
    if not shifts:
        return None
    a, b = shift_at(shifts, now)[1:3]
    for t in ([a - 1] if now < a + NOTE_UNTIL_S else []) + ([a] if now >= b - NOTE_FROM_S else []):
        name, x, y, day = shift_at(shifts, t)
        if not db.execute("SELECT 1 FROM log WHERE kind='shift' AND at >= ? AND shift = ?", (x, label(name, day))
                          ).fetchone() and any(r[2] == 'RUNNING' for r in S.spans(db, x, min(y, now))):
            return name, x, y <= now
    return None


def key_of(kind, day):                                    # W-2026-52 or M-2026-12: the week or the month of a day
    if kind == 'M':
        return 'M-%d-%02d' % (day.year, day.month)
    return 'W-%d-%02d' % day.isocalendar()[:2]


def bounds(shifts, key):
    """(from, to, its first day, the first day after it) of W-2026-52 or M-2026-12. ValueError: there is no such one"""
    m = re.match(r'([WM])-(20\d\d)-(\d\d)\Z', key or '')
    if not m:
        raise ValueError(key)
    y, n = int(m.group(2)), int(m.group(3))
    if m.group(1) == 'M':
        first = datetime.date(y, n, 1)
        after = datetime.date(y + n // 12, n % 12 + 1, 1)
    else:
        first = datetime.date(y, 1, 4)                    # (the 4th of January is always in week 1)
        first += DAY * (7 * (n - 1) - first.weekday())
        after = first + DAY * 7
    if key_of(m.group(1), first) != key:
        raise ValueError(key)
    return begins(shifts, first), begins(shifts, after), first, after


# ------------------------------------------------------------------------ audits and Red Rabbits, as the PLC judges them
def audits(st, db, start, end, now, margin=MARGIN_S):
    """What each machine's own log says of its audits and Red Rabbits from start to end:
    (audits, Red Rabbits, tote counts, {the entry's id: how late it was, or what became of it}).

    The machine is the judge. At a deadline that was missed the PLC writes "missed - cell held" and goes on to the next
    deadline; the audit that ends the hold is written as the next deadline's or as none's, never as the missed one's. So
    a hold ends with the first audit after it, or with the first real count after a tote No, which counts as the audit.
    A machine with two sides counts the LH, then the RH: the RH line ends it. A deadline that was met has no line of its
    own: it is an audit's line that names a deadline."""
    done, rabbits, totes, marks = [], [], [], {}
    held = {r[0] for r in db.execute("SELECT machine FROM log WHERE until IS NULL AND kind IN ('fault', 'late', "
                                     "'notice') AND +kind = 'late' AND text NOT LIKE '%rabbit%'")
            } if now < end + margin else ()
    m = None
    for r in db.execute("SELECT * FROM log WHERE kind='line' AND n IN (1, 3, 4, 18, 21, 22, 23, 24) AND at >= ? AND "
                        'at < ? ORDER BY machine, at, id', (start - margin, end + margin)):
        if r['machine'] != m:
            _still(holds if m else (), m in held, marks)
            m, holds, last, met, lh = r['machine'], [], None, {}, 0
        f = W.read(r['wire'])
        t, e, off = S.when(f, r['at']), r['n'], r['a'] - r['b'] if r['n'] in (1, 3) else 0
        x = dict(m=m, press=r['press'] or 0, t=t, slot=f['slot'], who=r['who'], id=r['id'], late=None, off=off,
                 again=bool(holds))                       # (again: it ended a hold, and counts for the next one too)
        here = start <= t < end
        if e == 4:
            x['who'], x['again'] = '', False
            holds.append(x)
            if here:
                done.append(x)
        elif e == 18:                                     # a download: the hold went with the old program
            _still(holds, False, marks)
            holds = []
        elif f['side'] == 1 and e != 22 and e != 23:      # LH: the RH's line is still to come
            lh = off
        elif e in (1, 3):
            x['off'], lh = off or lh, 0
            for h in holds:
                h['late'], h['who'], h['off'] = max(0, int(round((t - h['t']) / 60))), r['who'], x['off']
                marks[h['id']] = {'late': h['late'], 'who': r['who'], 'by': r['id']}
                marks[r['id']] = {'late': max(h['late'], marks.get(r['id'], {}).get('late', 0))}
            if e == 3 and here:
                totes.append(x)
            if e == 1 and x['slot'] and here and t - met.get(x['slot'], -1e9) > SAME_DEADLINE_S:
                done.append(x)
            if x['slot']:
                met[x['slot']] = t
            holds, last = [], t
        else:
            x['what'] = {21: 'passed', 24: 'skipped'}.get(e, 'failed')
            if last is not None and 0 <= t - last < SAME_DEADLINE_S:
                x['late'] = int(round((t - last) / 60))
                if x['late'] > RABBIT_MIN:
                    marks[r['id']] = {'late': x['late']}
            if here:
                rabbits.append(x)
            last = None
    _still(holds if m else (), m in held, marks)
    return done, rabbits, totes, marks


def _still(holds, now, marks):                            # nobody has done it: it is held now, or we do not know how it
    for h in holds:                                       # ended
        h['late'] = -1
        marks[h['id']] = {'held': True} if now else {}


def by_person(done, rabbits):
    """[(name, audits, on time, late, the longest in minutes, Red Rabbits, late ones, failed ones)], the most late first.
    A late audit stands with the one who did it in the end; one that nobody has done yet is nobody's"""
    out = {}
    for x in done:
        if x['who'] and not x['again']:
            p = out.setdefault(x['who'].lower(), [x['who'], 0, 0, 0, 0, 0, 0, 0])
            p[1] += 1
            p[2 if x['late'] is None else 3] += 1
            p[4] = max(p[4], x['late'] or 0)
    for x in rabbits:
        if x['what'] != 'skipped':
            p = out.setdefault(x['who'].lower(), [x['who'], 0, 0, 0, 0, 0, 0, 0])
            p[5] += 1
            p[6] += (x['late'] or 0) > RABBIT_MIN
            p[7] += x['what'] == 'failed'
    return sorted((tuple(p) for p in out.values()), key=lambda p: (-p[3], -p[6], p[0].lower()))


# -------------------------------------------------------------------------------------------- what a stretch of time was
def name_of(st, m):
    return st.tables[m]['name'] if m in st.tables else 'Board ' + m


def figures(st, db, shifts, start, end, now):
    """all that is said of the time from start to end, in plain lists that can be kept as they are. The words of the
    faults are in it: a later program may give a number other words"""
    to = max(start, min(end, now))
    cells, last, lost = {}, None, {}
    shifts = shifts or BLOCKS

    def cell(m, press):
        return cells.setdefault((m, press or 0), dict(sec=dict.fromkeys(S.STATUSES, 0.0), stops=0, faults={}, good=0,
                                                      rejects=0, calls=0, due=0, late=0, quiet=0.0))
    grid, day = [], shift_at(shifts, start)[3]            # [from, to, the day, which shift]
    while begins(shifts, day) < to:
        grid += [(a, b, day, i) for i, (_, a, b) in enumerate(turns(shifts, day))]
        day += DAY
    begin = [g[0] for g in grid]
    for m, press, status, n, a, b in S.spans(db, start, to):
        c = cell(m, press)
        c['sec'][status] += b - a
        if status == 'NO SIGNAL' or status == 'INACTIVE' and n == S.UNPLUGGED:
            c['quiet'] += b - a                           # (after an hour it is INACTIVE, but nobody heard it)
        if status == 'FAULT':                             # (a fault that follows on another is the same stop)
            c['stops'] += not (last and last[0] == m and a - last[1] < 1)
            last = (m, b)
            x = c['faults'].setdefault(n, [0.0, 0])
            x[0], x[1] = x[0] + b - a, x[1] + 1
        if status in ('FAULT', 'RUNNING', 'AUDIT LATE'):
            i = max(0, bisect_right(begin, a) - 1)
            while i < len(grid) and grid[i][0] < b:
                x = lost.setdefault(i, dict.fromkeys(('FAULT', 'RUNNING', 'AUDIT LATE'), 0.0))
                x[status] += max(0.0, min(b, grid[i][1]) - max(a, grid[i][0]))
                i += 1
    for r in db.execute('SELECT machine, press, sum(good), sum(reject) FROM part WHERE quarter >= ? AND quarter < ? '
                        'GROUP BY machine, press', (int(start // S.QUARTER_S), int(-(-to // S.QUARTER_S)))):
        c = cell(r[0], r[1])
        c['good'], c['rejects'] = r[2], r[3]
    calls = {}
    for r in db.execute("SELECT machine, press, who, count(*) FROM log WHERE kind='call' AND at >= ? AND at < ? "
                        'GROUP BY machine, press, who', (start, to)):
        cell(r[0], r[1])['calls'] += r[3]
        calls[r[2]] = calls.get(r[2], 0) + r[3]
    done, rabbits, totes, _ = audits(st, db, start, to, now)
    table = [[n] + [0] * 9 for n, _ in shifts]            # due, late, longest, count off, Red Rabbits, late, failed,
    for x in done:                                        # skipped, tote No
        t = _row(table, grid, begin, x['t'] - 60)         # (at the change of shifts it was the old shift's to do)
        t[1] += 1
        t[2] += x['late'] is not None
        t[3] = max(t[3], x['late'] or 0)
        t[4] += bool(x['off'])
        c = cell(x['m'], x['press'])
        c['due'], c['late'] = c['due'] + 1, c['late'] + (x['late'] is not None)
    for x in rabbits:
        t = _row(table, grid, begin, x['t'])
        t[5] += 1
        t[6] += (x['late'] or 0) > RABBIT_MIN and x['what'] != 'skipped'
        t[7] += x['what'] == 'failed'
        t[8] += x['what'] == 'skipped'
    for x in totes:
        _row(table, grid, begin, x['t'])[9] += 1
    return {
        'from': start, 'to': to, 'shifts': [n for n, _ in shifts], 'audits': table,
        'calls': sorted(([k or '', v] for k, v in calls.items()), key=lambda x: (-x[1], x[0])),
        'lost': [[d.isoformat(), i, round(x['FAULT']), round(x['RUNNING'])] for g, (a, _, d, i) in enumerate(grid)
                 for x in (lost.get(g) or dict.fromkeys(('FAULT', 'RUNNING'), 0),) if a < to],
        'cells': [dict(m=m, name=name_of(st, m), press=p, sec=[round(c['sec'][w]) for w in S.STATUSES],
                       stops=c['stops'], good=c['good'], rejects=c['rejects'], calls=c['calls'], due=c['due'],
                       late=c['late'], quiet=round(c['quiet']),
                       faults=sorted(([n, round(s), k] + list(st.alarm(m, n)[1:3]) for n, (s, k) in c['faults'].items()),
                                     key=lambda x: (-x[1], x[0])))
                  for (m, p), c in sorted(cells.items())]}


def _row(table, grid, begin, t):
    return table[grid[max(0, bisect_right(begin, t) - 1)][3]] if grid else table[0]


def total(f, word):                                       # seconds of one status, over all machines
    i = S.STATUSES.index(word)
    return sum(c['sec'][i] for c in f['cells'])


def short(f):
    """the few numbers of a stretch that the small bars and the comparisons need"""
    sec = {w: total(f, w) for w in S.STATUSES}
    return dict(down=sec['FAULT'], run=S.share(sec), good=sum(c['good'] for c in f['cells']),
                calls=sum(n for _, n in f['calls']), due=sum(t[1] for t in f['audits']),
                late=sum(t[2] for t in f['audits']), stops=sum(c['stops'] for c in f['cells']),
                by=[[c['m'], c['press'], c['sec'][S.STATUSES.index('FAULT')], c['stops']] for c in f['cells']])


def there(sec):                                           # the time a machine was there to run, of its seconds by status
    return sum(sec) - sec[S.STATUSES.index('INACTIVE')] - sec[S.STATUSES.index('NO SIGNAL')]


def said(s):                                              # seconds, as a report says them
    m = int(round(s / 60.0))
    return '%d min' % m if m < 100 else '%.1f h' % (m / 60.0)


def signed(f):
    """the shift in numbers, as they stood when its note was signed: a line under the note, kept with it"""
    x, down = short(f), {}
    for c in f['cells']:
        down[c['name']] = down.get(c['name'], 0) + c['sec'][S.STATUSES.index('FAULT')]
    worst = ', '.join('%s %s' % (n, said(s)) for s, n in sorted(((s, n) for n, s in down.items() if s >= 60),
                                                                key=lambda x: (-x[0], x[1]))[:3])
    out = ['%s good parts' % format(x['good'], ',')] + (['run time %d%%' % x['run']] if x['run'] is not None else [])
    out += ['%s down%s' % (said(x['down']), ' (%s)' % worst if worst else ''),
            '%d call%s for help' % (x['calls'], '' if x['calls'] == 1 else 's')]
    out += ['%d of %d audits late' % (x['late'], x['due'])] if x['due'] else []
    return 'The shift as it stood at signing: %s.' % ', '.join(out)


# ------------------------------------------------------------------------------------------------------ did the fix work
def fixes(st, db, start, end, now, most=6):
    """what a fault cost before the note that says it was fixed, and after it. A note counts when it was written on the
    fault itself (its ref is the fault's entry). Of several on one fault the first and the last count"""
    to, found = min(end, now), {}
    for r in db.execute("SELECT e.*, f.n fault, f.text said, f.machine mine FROM log e JOIN log f ON f.id = e.ref AND "
                        "f.kind='fault' WHERE e.kind='maint' AND e.at >= ? AND e.at < ? ORDER BY e.at", (start, to)):
        found.setdefault((r['mine'], r['fault']), []).append(r)
    out = []
    for (m, n), notes in found.items():
        first, last = notes[0]['at'], notes[-1]['at']
        old, new = _cost(db, m, n, first - FIX_DAYS * 86400, first), _cost(db, m, n, last, to)
        if old is None:
            continue
        soon = to - last < FIX_LEAST * 86400 or new is None
        word = 'TOO SOON' if soon else 'HOLDING' if new < old / 2 else 'WORSE' if new > old * 1.25 else 'NO CHANGE'
        out.append(dict(m=m, name=name_of(st, m), press=notes[-1]['press'] or 0, fault=notes[-1]['said'],
                        spanish=st.alarm(m, n)[2], note=notes[-1]['id'], at=last, times=len(notes),
                        text=notes[-1]['text'][:200], old=old, new=new, word=word))
    return sorted(out, key=lambda x: -x['old'])[:most]


def _cost(db, m, n, a, b):
    """the percent of its time a machine was down with this fault. None: it was there for less than two days"""
    rows = S.spans(db, a, b, m) if b > a else []
    whole = sum(y - x for _, _, w, _, x, y in rows if w not in ('INACTIVE', 'NO SIGNAL'))
    if whole < 2 * 86400:
        return None
    return round(100 * sum(y - x for _, _, w, k, x, y in rows if w == 'FAULT' and k == n) / whole, 2)


# ----------------------------------------------------------------------------------------------------------- the reports
def begun(db):                                            # when the first machine was heard, or None
    return db.execute('SELECT min(since) FROM shown').fetchone()[0]


def kept(db, key):                                        # a report as it was issued, or None
    r = db.execute('SELECT issued, data FROM report WHERE id=?', (key,)).fetchone()
    return dict(json.loads(r['data']), issued=r['issued']) if r else None


def report(st, db, shifts, key, now):
    """the report of a week or a month, worked out from what is in the database now. ValueError: there is no such one"""
    a, b, first, after = bounds(shifts, key)
    if a >= now:
        raise ValueError(key)
    kind, old = key[0], begun(db)
    f = figures(st, db, shifts, a, b, now)
    was_key = key_of(kind, first - DAY)
    pa, pb = bounds(shifts, was_key)[:2]
    so_far = now < b                                      # (it still runs: held against as much of the one before)
    was = None
    if old is not None and old <= pa + 86400:             # (only if the one before was heard from its beginning)
        done = None if so_far else kept(db, was_key)
        was = done['short'] if done else short(figures(st, db, shifts, pa, min(pb, pa + now - a) if so_far else pb, now))
    weeks, n = [], WEEKS if kind == 'W' else MONTH_WEEKS
    monday = (first if kind == 'W' else after - DAY)
    monday -= DAY * monday.weekday()
    for i in range(n - 1, -1, -1):
        k = key_of('W', monday - DAY * 7 * i)
        wa, wb = bounds(shifts, k)[:2]
        if k == key:
            x = short(f)
        elif old is None or wb <= old or wa >= min(b, now):
            x = None
        else:
            x = kept(db, k) if wb <= min(b, now) else None
            x = x['short'] if x else short(figures(st, db, shifts, wa, min(wb, b), now))
        weeks.append([k, k == key if kind == 'W' else (monday - DAY * (7 * i - 3)).month == first.month, x])
    return dict(id=key, first=first.isoformat(), after=after.isoformat(), so_far=so_far, figures=f, short=short(f),
                was=was, was_id=was_key, weeks=weeks, fixes=fixes(st, db, a, b, now) if kind == 'M' else [],
                begun=old)


def due(st, db, shifts, now):
    """the weeks and months that are over and have no report yet, the oldest first"""
    old = begun(db)
    if old is None:
        return []
    have, out = {r[0] for r in db.execute('SELECT id FROM report')}, []
    for kind in 'WM':
        day = shift_at(shifts, old)[3]
        while True:
            key = key_of(kind, day)
            a, b, first, after = bounds(shifts, key)
            if b + ISSUE_S > now:
                break
            if key not in have:
                out.append((b, key))
            day = after
    return [k for _, k in sorted(out)]


def next_due(shifts, now):                                # when the next one can be issued
    day = shift_at(shifts, now - ISSUE_S)[3]
    return min(bounds(shifts, key_of(kind, day))[1] for kind in 'WM') + ISSUE_S


def issue(st, shifts, key, now):
    """a report is worked out once, and kept"""
    db = st.reader()
    try:
        data = report(st, db, shifts, key, now)
    finally:
        db.close()
    text = json.dumps(data, separators=(',', ':'))
    with st.lock:
        st.db.execute('INSERT OR IGNORE INTO report VALUES(?, ?, ?)', (key, now, text))


def listed(db):                                           # the reports there are, the newest first
    return [r[0] for r in db.execute('SELECT id FROM report ORDER BY id DESC')]
