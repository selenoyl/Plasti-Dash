"""The dashboard's pages, in the HMIs' look. By Ethan Brady & Ryan Raikes, 23 Dec 2026.

MONITOR for the screen on the wall, a page a machine, LOG with the notes, VERSION INFO and the sign-in. (REPORTS, AUDITS
and SHIFT NOTE are p833_dash_report_pages'.) Every text that comes from a PLC, a person or the network goes through
esc(). A person's name is on no page that can be read without signing in. Python's own library only, 3.6 or newer.
"""
import html
import re
import time
from urllib.parse import urlencode

import p833_dash_report as R
import p833_dash_store as S

ORDER = ('rsp_lh', 'rsp_rh', 'fsp_lh', 'fsp_rh', 'seatbelt', 'midgate', 'b_lower', 'hush', 'camcover', 'drainplug',
         'a_pillar', 'b_pillar', 'c_pillar_lh', 'c_pillar_rh')
SHORT = {'C-Pillar Upper LH': 'C-Pillar Up. LH', 'C-Pillar Upper RH': 'C-Pillar Up. RH'}        # on a tile
KINDS = {'fault': ('FAULT', 's-fault'), 'late': ('AUDIT HOLD', 's-audit-late'), 'notice': ('NOTICE', 'calm'),
         'line': ('AUDIT LOG', 'calm'), 'tote': ('TOTE', 'calm'),
         'start': ('PLC START', 'calm'), 'version': ('PLC VERSION', 'calm'), 'press': ('PRESS', 'calm'),
         'maint': ('MAINTENANCE', 's-red-rabbit'), 'turnover': ('TURNOVER', 's-red-rabbit'),
         'shift': ('SHIFT NOTE', 's-red-rabbit'), 'label': ('TOTE LABEL', 's-audit-late'),
         'done': ('FOLLOW-UP DONE', 'good'), 'fix': ('CORRECTION', 's-red-rabbit'), 'read': ('READ', 'calm'),
         'set': ('SHIFTS SET', 'calm')}
NOTES = tuple(k for k in S.PEOPLE if k not in ('read', 'set'))                # what people write in words
SHOW = (('', 'Everything but totes and notices', None), ('faults', 'Faults', ('fault',)),
        ('audits', 'Audits and Red Rabbits', ('line', 'late')), ('notes', 'Notes', NOTES),
        ('open', 'Open follow-ups', ()), ('totes', 'Totes and labels', ('tote', 'label')),
        ('plc', 'PLC starts, versions, press numbers', ('start', 'version', 'press')), ('all', 'Everything', None))
CALLS = "(e.kind = 'call' OR e.kind = 'line' AND e.n IS 28)"          # a call for help, and a PLC's own line about one
WRITE = (('maint', 'Maintenance'), ('turnover', 'Turnover meeting'), ('shift', 'Shift note'),
         ('label', 'Tote label problem'))
LABELS = ('Tote label did not print', 'Tote label does not scan', 'Tote label has the wrong count',
          'Tote label is for the wrong part')             # what one tap saves
MOST = 4000                                               # letters in a note
PAGE = 40                                                 # entries on a page of LOG
esc = html.escape


# --------------------------------------------------------------------------------------------------------- small things
def clock(t):                                             # (strftime's hour without its zero is not on every system)
    h, m = time.localtime(t)[3:5]
    return '%d:%02d %s' % (h % 12 or 12, m, 'AM' if h < 12 else 'PM')


def date(t, words):                                       # strftime's words, and * for the day without its zero
    x = time.localtime(t)
    return time.strftime(words, x).replace('*', str(x[2]))


def options(rows, on):                                    # of a pick list: [(value, text)] and the one picked
    return ''.join('<option value="%s"%s>%s</option>' % (esc(str(v)), ' selected' if v == on else '', esc(t))
                   for v, t in rows)


def day(t):
    return date(t, '%a * %b')


def moment(t, now):                                       # as short as it can be said
    a, b = time.localtime(t), time.localtime(now)
    if a[:3] == b[:3]:
        return clock(t)
    if 0 < now - t < 6 * 86400:
        return time.strftime('%a ', a) + clock(t)
    return date(t, '* %b ' if a[0] == b[0] else '* %b %Y ') + clock(t)


def full(t):
    return date(t, '%a * %b %Y, ') + clock(t)


def long(s):
    m = int(s // 60)
    if m < 1:
        return 'just now'
    if m < 60:
        return '%d min' % m
    if m < 48 * 60:
        return '%d h %d m' % (m // 60, m % 60) if m % 60 else '%d h' % (m // 60)
    return '%d days' % (m // 1440)


def number(n):
    return 'N-%06d' % n


def pill(text, css, style=''):
    return '<span class="pill %s"%s>%s</span>' % (css, ' style="%s"' % style if style else '', esc(text))


def css_of(status):
    return 's-' + status.lower().replace(' ', '-')


def count(n, one, many=None):
    return '%s %s' % (format(n, ','), one if n == 1 else many or one + 's')


def period(cfg, now):
    """(its name, when it began, "today" or "this shift"): the shift that runs now, if the plant's are set"""
    if not cfg.get('shifts'):
        return 'TODAY', S.midnight(now), 'today'
    name, start = R.shift_at(cfg['shifts'], now)[:2]
    return name.upper(), start, 'this shift'


def shift_said(text):                                     # '2026-12-23 1st shift' as people say it
    m = re.match(r'(\d{4})-(\d\d)-(\d\d)(?: (.+))?\Z', text or '')
    if not m:
        return text or ''
    t = time.mktime((int(m.group(1)), int(m.group(2)), int(m.group(3)), 12, 0, 0, 0, 0, -1))
    return (m.group(4) + ', ' if m.group(4) else '') + day(t)


# -------------------------------------------------------------------------------------------------- the floor, right now
def name_of(st, key):
    return st.tables[key]['name'] if key in st.tables else key or 'Whole floor'


def machines(st, cfg):                                    # the machines' keys in the order of the tiles
    want = cfg.get('machines') or ORDER
    return [k for k in want if k in st.tables] + ([] if cfg.get('machines') else sorted(set(st.tables) - set(ORDER)))


def look(st, db, now, start):
    """what is known about every machine: {key: dict}. Machines nothing was ever heard from are not in it"""
    rows = S.spans(db, start, now)
    sec, made = S.seconds(rows), S.parts(db, start, now)
    boards = {r['id']: r for r in db.execute('SELECT * FROM board')}
    out = {}
    for s in db.execute('SELECT * FROM stream WHERE heard IS NOT NULL ORDER BY heard'):
        m = s['machine']                                  # (two streams for one machine: the last one heard counts)
        w, since = S.last_shown(db, s['src'])
        x = dict(key=m, name=name_of(st, m) if m in st.tables else 'Board ' + s['board'], src=s['src'],
                 sure=s['sure'], heard=s['heard'], board=boards.get(s['board']), status=None, since=s['heard'], n=None,
                 press=w['press'] if w else None, good=made.get(m, (0, 0))[0], rejects=made.get(m, (0, 0))[1],
                 sec=sec.get(m) or dict.fromkeys(S.STATUSES, 0.0))
        if now - s['heard'] > S.QUIET_S:
            x['status'], x['n'] = S.silence(now - s['heard'])
            x['was'] = w['n'] if w and w['status'] == 'FAULT' else None         # it was down as it went quiet
        elif w and w['until'] is None:
            x['status'], x['since'], x['n'] = w['status'], since, w['n']
        x['run'] = S.share(x['sec'])
        x['last'] = db.execute("SELECT * FROM log WHERE machine=? AND kind='fault' ORDER BY at DESC, id DESC LIMIT 1",
                               (m,)).fetchone()
        out[m] = x
    return out


def silent(x, now):                                       # why nothing is heard, as far as the laptop can tell
    b = x['board']
    if b and now - b['seen'] <= S.QUIET_S:
        return 'Its board is there, its PLC is not heard: is it off? Else check the wire to the board.'
    return 'Its board is silent too: is the machine unplugged? Else check the board\'s power and Wi-Fi.'


def tile(st, x, key, now):
    name = name_of(st, key)
    name = '<b>%s</b>' % esc(SHORT.get(name, name))
    if x is None:
        return ('<div class="card tile never"><div class="t nm">%s</div><div class="st">%s</div><div class="msg mut">'
                'Nothing was ever heard from it.</div></div>' % (name, pill('NOT HOOKED UP YET', 's-not-yet')))
    status = x['status'] or 'NO SIGNAL'
    press = '<span class="tr">press %d</span>' % x['press'] if x['press'] else ''
    loud, out = status == 'FAULT', ''
    top = ('<div class="t nm">%s%s</div><div class="st">%s<b>%s</b></div>' % (
        name, press, pill(status, css_of(status)), long(now - x['since'])))
    if x['status'] is None:
        out = '<div class="msg mut">It has just started. Its state comes in a moment.</div>'
    elif status == 'NO SIGNAL' or x['n'] == S.UNPLUGGED and status == 'INACTIVE':
        out = '<div class="msg">Last heard %s. <span class="mut">%s</span></div>' % (
            moment(x['heard'], now), esc(silent(x, now)))
        if x.get('was'):
            out += '<div class="lf" style="-webkit-line-clamp:1"><span class="mut">Was down:</span> %s</div>' % esc(
                st.alarm(key, x['was'])[1])
    else:
        run = '-' if x['run'] is None else '%d%%' % x['run']
        out = ('<div class="nums"><span><b>%s</b> good</span><span><b>%s</b> run time</span></div>'
               % (format(x['good'], ','), run))
        if status in ('FAULT', 'AUDIT LATE'):
            text = 'Since %s' % moment(x['since'], now), st.alarm(key, x['n'])[1]
        elif status == 'INACTIVE':
            text = 'Since %s' % moment(x['since'], now), 'Nobody at it for an hour'
        elif x['last']:
            text = 'Last fault %s' % moment(x['last']['at'], now), x['last']['text']
        else:
            text = 'No fault heard yet', ''
        out += '<div class="lf"><span class="mut">%s</span><br>%s</div>' % tuple(esc(t) for t in text)
    css = ' loud' if loud else ' quiet' if status in ('INACTIVE', 'NO SIGNAL') else ''
    return '<a href="/machine?%s" class="card tile%s">%s%s</a>' % (esc(urlencode({'m': key})), css, top, out)


def down_for(s):
    return '%d min' % round(s / 60) if s >= 60 else '%d s' % s


def bars(st, rows):
    return ''.join('<div class="b"><div class="bl"><b>%s</b></div><div class="br"><i class="bar" style="--k:%.3f"></i>'
                   '<b>%s</b><span class="mut">%s, %s</span></div></div>' % (
                       esc(st.alarm(m, n)[1]), s / rows[0][2], down_for(s), esc(SHORT.get(name_of(st, m), name_of(
                           st, m))), count(c, 'time'))
                   for m, n, s, c in rows)


def monitor(st, db, cfg, now):
    """what is on the screen, without its head: dash.js asks for it every five seconds"""
    label, start, words = period(cfg, now)
    x = look(st, db, now, start)
    keys = machines(st, cfg)
    here = [x[k] for k in keys if k in x]
    running = sum(y['status'] == 'RUNNING' for y in here)
    all_ = {w: sum(y['sec'][w] for y in here) for w in S.STATUSES}
    run = S.share(all_)
    chips = ''.join('<div class="chip">%s<span>%s</span></div>' % (pill(str(c), css_of(w)), w.lower()) for w, c in (
        (w, sum((y['status'] or 'NO SIGNAL') == w for y in here)) for w in S.STATUSES if w != 'RUNNING') if c)
    lost = sorted(set(x) - set(keys))
    if lost:
        chips += '<div class="chip">%s<span>not in the list: see VERSION INFO</span></div>' % pill(
            str(len(lost)), 'warn')
    chips = chips or ('' if here else '<div class="chip mut">Waiting for the first board</div>')
    grid = ('<div class="card tile wide"><div class="t nm">THE FLOOR NOW</div><div class="hero"><b>%d</b><span>of %s'
            '<br>running</span><div class="kv"><b>%s</b><i>good parts %s</i></div><div class="kv"><b>%s</b>'
            '<i>run time</i></div></div><div class="chips">%s</div></div>' % (
                running, count(len(here), 'machine'), format(sum(y['good'] for y in here), ','), words,
                '-' if run is None else '%d%%' % run, chips))
    grid += ''.join(tile(st, x.get(k), k, now) for k in keys)
    rows = [r for r in S.costliest(S.spans(db, start, now)) if r[0] in keys and r[2] >= 1][:4]
    held = sorted((y for y in here if y['status'] == 'AUDIT LATE'), key=lambda y: y['since'])
    todo = db.execute(OPEN + ' ORDER BY e.at DESC, e.id DESC').fetchall()
    side = (card('CALLS FOR HELP', 'last 8 hours', last_calls(st, db, now))
            + card('AUDITS AND RED RABBITS', words + (', %d held now' % len(held) if len(held) > 1 else ''),
                   audits(st, db, held, start, now))
            + card('MOST DOWN TIME', words, bars(st, rows) or nothing('No machine was down.' if here else
                                                                      'Nothing heard yet.'))
            + card('OPEN FOLLOW-UPS', '%d open' % len(todo) if todo else '', follow(st, todo, R.unsigned(
                db, cfg.get('shifts'), now)), 'last'))
    down = sorted((y for y in here if y['status'] == 'FAULT'), key=lambda y: y['since'])
    if down:
        y, more = down[0], [z['name'].upper() for z in down[1:]]
        en, es = st.alarm(y['key'], y['n'])[1:3]
        said = long(now - y['since']).replace('just now', 'JUST NOW')
        strip = '<div class="strip bad"><div>%s DOWN %s: %s</div><p>%s parada: %s%s</p></div>' % (
            esc(y['name'].upper()), said.upper(), esc(en), esc(y['name']), esc(es),
            ' &nbsp;&middot;&nbsp; ALSO DOWN: ' + esc(', '.join(more)) if more else '')
    elif here and any(y['status'] not in (None, 'NO SIGNAL', 'INACTIVE') for y in here):
        strip = '<div class="strip"><div>NO MACHINE IS DOWN</div><p>Ninguna m\u00e1quina parada</p></div>'
    elif not here:
        strip = ('<div class="strip"><div>NO MACHINE IS HOOKED UP YET</div><p>Ninguna m\u00e1quina conectada '
                 'todav\u00eda</p></div>')
    elif all(y['status'] in (None, 'NO SIGNAL') for y in here):
        strip = '<div class="strip"><div>NO SIGNAL FROM ANY MACHINE</div><p>Sin se\u00f1al de ninguna</p></div>'
    else:
        strip = '<div class="strip"><div>NO MACHINE IS RUNNING</div><p>Ninguna m\u00e1quina en marcha</p></div>'
    dim = bool(here) and all(y['status'] == 'INACTIVE' for y in here)
    return ('<div data-clock="%s &nbsp;%s" data-dim="%d"><div class="main"><div class="grid">%s</div>'
            '<div class="side">%s</div></div>%s</div>' % (day(now), clock(now), dim, grid, side, strip))


def card(title, right, body, css=''):
    return '<div class="card %s"><div class="t">%s%s</div>%s</div>' % (
        css, esc(title), '<span class="tr">%s</span>' % esc(right) if right else '', body)


def nothing(text):
    return '<div class="sum mut">%s</div>' % esc(text)


def last_calls(st, db, now):                              # (the paging program does not know who answered)
    out = ''
    for r in db.execute("SELECT * FROM log WHERE kind='call' AND at>? ORDER BY at DESC, id DESC LIMIT 3",
                        (now - 8 * 3600,)):
        out += ('<div class="row"><div><div class="c1">%s<span>%s</span></div><div class="c2">%s</div></div><div '
                'class="c3">%s</div></div>' % (esc(name_of(st, r['machine'])), esc(r['who'] or ''), esc(r['text']),
                                               long(now - r['at'])))
    return out or nothing('No call for help.')


def audits(st, db, held, start, now):
    out = ''
    for y in held[:1]:                                    # the one that is held the longest
        out += '<div class="row"><div><div class="c1">%s</div><div class="c2">%s</div></div>%s</div>' % (
            esc(y['name']), esc(st.alarm(y['key'], y['n'])[1]),
            pill('HELD ' + long(now - y['since']).replace('just now', 'NOW').upper(), 's-audit-late'))
    done, rabbits, totes, _ = R.audits(st, db, start, now + 1, now, R.SAME_DEADLINE_S)
    skipped = db.execute("SELECT count(*) FROM log WHERE kind='line' AND n=7 AND at>=?", (start,)).fetchone()[0]
    if not (done or rabbits or totes or skipped or out):
        return nothing('No audit heard yet.')
    late, what = sum(x['late'] is not None for x in done), [x['what'] for x in rabbits]
    out += '<div class="sum">Audits: <b>%d</b> on time, <b>%d</b> late, <b>%d</b> skipped<br>' % (
        len(done) - late, late, skipped)
    out += 'Red Rabbits: <b>%d</b> passed, <b>%d</b> failed, <b>%d</b> skipped' % tuple(
        what.count(w) for w in ('passed', 'failed', 'skipped'))
    if totes:
        out += '<br>Tote counts that were off: <b>%d</b>' % len(totes)
    return out + '</div>'


OPEN = ("SELECT * FROM log e WHERE e.follow=1 AND NOT EXISTS (SELECT 1 FROM log d WHERE d.ref=e.id AND d.kind='done')")


def follow(st, rows, missing=None):                       # (the text only: names stay behind the sign-in)
    out = ('<a class="note" href="/shift?at=%d"><div><span class="ser">SHIFT NOTE</span><b>%s</b></div><div class="x">'
           '%s</div></a>' % (missing[1], esc(missing[0]), 'It ended and its note is not in yet.' if missing[2] else
                             'It ends soon and its note is not in yet.')) if missing else ''
    out += ''.join('<div class="note"><div><span class="ser">%s</span><b>%s</b></div><div class="x">%s</div></div>' % (
        number(r['id']), esc(name_of(st, r['machine'])), esc(r['text'])) for r in rows[:5])
    return '<div class="notes">%s</div>' % out if out else nothing('None.')


# ------------------------------------------------------------------------------------------------- the pages' own frames
def frame(cfg, title, body, css, refresh=''):
    return ('<!DOCTYPE html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n<meta name="viewport" '
            'content="width=device-width, initial-scale=1">\n%s<title>%s</title>\n'
            '<link rel="icon" href="/static/icon.svg">\n<link rel="stylesheet" href="/static/dash.css?v=%s">\n</head>\n'
            '<body class="%s" data-version="%s">\n%s\n</body>\n</html>\n' % (
                refresh, esc(title), cfg['version'], css, cfg['version'], body))


def head(cfg, left, now):
    test = pill(cfg['banner'], 'warn') if cfg.get('banner') else ''
    return ('<div class="head"><div class="left">%s%s</div><div class="logo"><img src="/static/logo.png?v=%s" '
            'alt="EPC Automation"></div><div class="clock" id="clock">%s &nbsp;%s</div></div>' % (
                test, left, cfg['version'], day(now), clock(now)))


def monitor_page(st, db, cfg, now):
    return frame(cfg, 'Plasti-Dash: MONITOR', (
        '<div class="screen">%s<div id="live">%s</div></div><div id="lost">NO ANSWER FROM THE LAPTOP SINCE '
        '<b id="since"></b>: WHAT IS SHOWN IS OLD</div><script src="/static/dash.js?v=%s"></script>' % (
            head(cfg, pill(period(cfg, now)[0], 'tag'), now), monitor(st, db, cfg, now), cfg['version'])), 'mon',
                 '<noscript><meta http-equiv="refresh" content="10"></noscript>\n')


MENU = (('MONITOR', '/monitor'), ('REPORTS', '/reports'), ('MACHINES', '/machine'), ('LOG', '/log'),
        ('SHIFT NOTE', '/shift'), ('AUDITS', '/audits'), ('FOLLOW-UPS', '/log?k=open'), ('VERSION INFO', '/version'))


def page(cfg, on, who, body, now):
    menu = ''.join('<a href="%s"%s>%s</a>' % (href, ' class="on"' if name == on else '', name) for name, href in MENU)
    menu += ('<form method="post" action="/logout"><button>SIGN OUT</button></form>' if who else
             '<form method="get" action="/login"><button>SIGN IN</button></form>')
    left = pill(who['name'], 'who') if who else ''
    return frame(cfg, 'Plasti-Dash: ' + on, '%s<div class="wrap"><div class="menu">%s</div>%s</div><script '
                 'src="/static/dash.js?v=%s"></script>' % (head(cfg, left, now), menu, body, cfg['version']), 'pc')


def login_page(cfg, now, target, error='', name='', note=''):
    said = '<div class="box%s">%s</div>' % ('' if error else ' ok', esc(error or note)) if error or note else ''
    return frame(cfg, 'Plasti-Dash: sign in', head(cfg, '', now) + (
        '<div class="sign"><div class="t">SIGN IN</div><div class="card"><div class="mut">The name and password you '
        'page with.</div>%s<form method="post" action="/login"><input type="hidden" name="next" value="%s">'
        '<label for="name">Name</label><input id="name" name="name" class="full" value="%s" autocomplete="username" '
        'autofocus required><label for="password">Password</label><input id="password" name="password" class="full" '
        'type="password" autocomplete="current-password" required><button class="do all">SIGN IN</button></form></div>'
        '<p class="mut">'
        '<a href="/monitor">MONITOR</a> and <a href="/version">VERSION INFO</a> need no sign-in.</p></div>'
        % (said, esc(target), esc(name))), 'pc')


# ------------------------------------------------------------------------------------------------------------- a machine
def machine_page(st, db, cfg, now, key, who, days=7):
    keys, x = machines(st, cfg), look(st, db, now, S.midnight(now))
    keys += sorted(set(x) - set(keys))
    if key not in keys:
        key = next((k for k in keys if k in x), keys[0])
    pick = options([(k, name_of(st, k) if k in st.tables else x[k]['name']) for k in keys], key)
    back = options([(d, t) for d, t in ((1, 'Today'), (7, 'Last 7 days'), (30, 'Last 30 days'))], days)
    top = ('<div class="t">MACHINES</div><form class="find" method="get" action="/machine"><select name="m" '
           'aria-label="Machine">%s</select><select name="d" aria-label="How far back">%s</select>'
           '<button class="do">SHOW</button></form>' % (pick, back))
    y = x.get(key)
    if not y:
        return page(cfg, 'MACHINES', who, '<div class="col grow">%s<div class="card">Nothing was ever heard from this '
                    'machine. It gets here with its next PLC program and its board.</div></div>' % top, now)
    today, status = S.midnight(now), y['status'] or 'NO SIGNAL'
    on = db.execute("SELECT * FROM log WHERE machine=? AND until IS NULL AND kind IN ('fault', 'late', 'notice') "
                    'ORDER BY at', (key,)).fetchall()
    alarms = ''.join('<div class="row"><div>%s</div><div class="mut since">since %s</div></div>' % (
        esc(r['text']), moment(r['at'], now)) for r in on)
    if now - y['heard'] > S.QUIET_S:
        alarms = '<div class="box">Last heard %s. %s</div>' % (moment(y['heard'], now), esc(silent(y, now))) + (
            '<div class="mut">On as it went quiet:</div>' + alarms if alarms else '')
    now_card = ('<div class="card"><div class="st now">%s<b>%s</b><span class="mut">since %s%s</span></div>%s</div>' % (
                    pill(status, css_of(status)), long(now - y['since']), moment(y['since'], now),
                    ', press %d' % y['press'] if y['press'] else '', alarms or '<div class="mut">Nothing is on.</div>'))
    spans = S.spans(db, today, now, key)
    end = time.mktime(time.localtime(today + 30 * 3600)[:3] + (0, 0, 0, 0, 0, -1))
    whole, strip, at = end - today, '', today
    for _, _, w, _, a, b in spans:
        if a > at + 1:
            strip += '<i style="width:%.3f%%"></i>' % (100 * (a - at) / whole)
        strip += '<i class="%s" style="width:%.3f%%" title="%s, %s to %s"></i>' % (
            css_of(w), 100 * (b - max(a, at)) / whole, w, clock(a), clock(b))
        at = b
    hours = ''.join('<span>%s</span>' % h for h in ('12 AM', '3 AM', '6 AM', '9 AM', '12 PM', '3 PM', '6 PM', '9 PM',
                                                    '12 AM'))
    seen = [w for w in S.STATUSES if y['sec'][w] >= 1]
    legend = ''.join('<span><i class="%s"></i>%s <b>%s</b></span>' % (
        css_of(w), w.capitalize(), long(y['sec'][w]).replace('just now', 'under a minute')) for w in seen)
    made = dict(db.execute('SELECT quarter / 4 * 4, sum(good) FROM part WHERE machine=? AND quarter>=? GROUP BY 1',
                           (key, int(today // S.QUARTER_S))).fetchall())
    top_n, cols = max(list(made.values()) + [1]), ''
    for h in range(int(round(whole / 3600))):
        t = today + h * 3600
        n = made.get(int(t // S.QUARTER_S) // 4 * 4, 0)
        cols += '<div title="%s to %s: %s"><b>%s</b><i style="height:%dpx"></i><span>%s</span></div>' % (
            clock(t), clock(t + 3600), count(n, 'good part'), n if n > 0 else '', round(105 * max(n, 0) / top_n),
            clock(t).replace(':00 ', '').lower()[:-1] if t <= now else '')
    totes = db.execute("SELECT count(*) FROM log WHERE machine=? AND kind='tote' AND at>=?", (key, today)).fetchone()[0]
    rejects = '<div><b>%d</b>rejects</div>' % y['rejects'] if (st.tables.get(key) or {}).get('counts_rejects') else ''
    day_card = ('<div class="card"><div class="t">TODAY</div><div class="day">%s</div><div class="hours">%s</div>'
                '<div class="leg">%s</div><div class="big"><div><b>%s</b>good parts</div>%s<div><b>%s</b>run time</div>'
                '<div><b>%s</b>full totes</div></div><div class="cols">%s</div><div class="mut tiny">Good parts by the '
                'hour</div></div>' % (strip, hours, legend, format(y['good'], ','), rejects,
                                      '-' if y['run'] is None else '%d%%' % y['run'], totes, cols))
    start = S.midnight(now - (days - 1) * 86400)
    rows = S.costliest(S.spans(db, start, now, key))
    table = ''.join('<tr><td>%s</td><td class="n">%d</td><td class="n"><b>%s</b></td></tr>' % (
        esc(st.alarm(key, n)[1]), c, down_for(s)) for _, n, s, c in rows[:12])
    worst = ('<div class="card"><div class="t">WHAT STOPPED IT<span class="tr">%s</span></div>%s</div>' % (
        {1: 'today', 7: 'last 7 days', 30: 'last 30 days'}[days],
        '<table class="vt"><tr><th>Fault</th><th class="n">Times</th><th class="n">Down</th></tr>%s</table>' % table
        if table else '<div class="mut" style="margin-top:8px">No fault.</div>'))
    link = '<p><a class="small" href="/log?%s">ITS LOG</a></p>' % esc(urlencode({'m': key}))
    return page(cfg, 'MACHINES', who, '<div class="col grow">%s%s<div class="two"><div>%s</div><div>%s%s</div></div>'
                '</div>' % (top, now_card, day_card, worst, link), now)


# ----------------------------------------------------------------------------------------------------------------- LOG
def like(word):
    return '%' + word.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'


def date_of(text, end=False):                             # '2026-12-23' as a time, or None
    m = re.match(r'(\d{4})-(\d\d)-(\d\d)\Z', text or '')
    try:
        return time.mktime((int(m.group(1)), int(m.group(2)), int(m.group(3)) + end, 0, 0, 0, 0, 0, -1)) if m else None
    except (OverflowError, ValueError):
        return None


def search(st, q):
    """what the search boxes ask for as (SQL, values). q: {'q', 'm', 'k', 'from', 'to'}. Every word has to be there; a
    number with "press" before it is a press, and N-000123 is that entry"""
    where, args = ['1'], []
    text = q.get('q', '')
    for m in re.findall(r'\bpress\s+(\d{1,3})\b', text, re.I):
        where.append('e.press=?')
        args.append(int(m))
    for word in re.sub(r'\bpress\s+\d{1,3}\b', ' ', text, flags=re.I).split()[:8]:
        some = ["e.text LIKE ? ESCAPE '\\'", "e.who LIKE ? ESCAPE '\\'"]
        mine = [like(word)] * 2
        keys = [k for k, t in st.tables.items() if word.lower() in t['name'].lower()]
        if keys:
            some.append('e.machine IN (%s)' % ','.join('?' * len(keys)))
            mine += keys
        n = re.match(r'(?:n-?)?(\d{1,12})\Z', word, re.I)
        if n:
            some.append('e.id=?')
            mine.append(int(n.group(1)))
        where.append('(%s)' % ' OR '.join(some))
        args += mine
    if q.get('m'):
        where.append('e.machine=?' if q['m'] != '-' else 'e.machine IS NULL')
        args += [q['m']] if q['m'] != '-' else []
    kind = q.get('k', '')
    if kind == 'open':
        where.append("e.follow=1 AND NOT EXISTS (SELECT 1 FROM log d WHERE d.ref=e.id AND d.kind='done')")
    elif kind == '':
        where.append("e.kind NOT IN ('notice', 'tote', 'read')")
    elif kind != 'all':
        kinds = next((k for key, _, k in SHOW if key == kind), None) or ()
        where.append('e.kind IN (%s)' % ','.join('?' * len(kinds)))
        args += kinds
    a, b = date_of(q.get('from')), date_of(q.get('to'), True)
    if a is not None:
        where.append('e.at>=?')
        args.append(a)
    if b is not None:
        where.append('e.at<?')
        args.append(b)
    return ' AND '.join(where), args


def words_of(text):                                       # what was searched for, without the press
    return re.sub(r'\bpress\s+\d{1,3}\b', ' ', text, flags=re.I).split()[:8]


def a_page(db, where, args, q, path):
    """the entries that are asked for, the newest first and so many at a time: (rows, the way to the older ones)"""
    m = re.match(r'(\d{1,12}(?:\.\d{1,7})?)_(\d{1,12})\Z', q.get('before', ''))
    if m:
        where, args = where + ' AND (e.at, e.id) < (?, ?)', args + [float(m.group(1)), int(m.group(2))]
    rows = db.execute('SELECT * FROM log e WHERE %s ORDER BY e.at DESC, e.id DESC LIMIT %d' % (where, PAGE + 1),
                      args).fetchall()
    if len(rows) <= PAGE:
        return rows, ''
    last = rows[PAGE - 1]
    older = dict({k: v for k, v in q.items() if v and k != 'saved'}, before='%.7f_%d' % (last['at'], last['id']))
    return rows[:PAGE], '<p class="mid"><a class="do" href="%s?%s">OLDER ONES</a></p>' % (path, esc(urlencode(older)))


def marked(text, words):                                  # the searched words in the text, marked
    if not words:
        return esc(text)
    parts = re.split('(%s)' % '|'.join(re.escape(w) for w in words), text, flags=re.I)
    return ''.join('<mark>%s</mark>' % esc(p) if i % 2 else esc(p) for i, p in enumerate(parts))


def entry(st, r, refs, words, now, silent_):
    tag, css = KINDS[r['kind']]
    foot, tags = [], ''
    if r['kind'] in ('fault', 'late', 'notice'):
        foot.append('%s, cleared %s' % (long(r['until'] - r['at']).replace('just now', 'under a minute'),
                                        moment(r['until'], now)) if r['until'] is not None else
                    'on when the machine was last heard' if r['machine'] in silent_ else '<b>STILL ON</b>')
    if r['who']:
        foot.append(marked(r['who'], words))
    if r['shift']:
        foot.append(esc(shift_said(r['shift'])))
    if r['ref']:
        foot.append('%s <a class="small" href="/log?q=%s&amp;k=all">%s</a>' % (
            {'fix': 'corrects', 'done': 'closes', 'maint': 'about', 'read': 'has read'}.get(r['kind'], 'see'),
            number(r['ref']), number(r['ref'])))
    mine = refs.get(r['id'], ())
    for f in mine:
        foot.append('read by ' + esc(f['who'] or '') if f['kind'] == 'read' else
                    '%s <a class="small" href="/log?q=%s&amp;k=all">%s</a>' % (
            {'fix': 'corrected by', 'done': 'closed by', 'maint': 'what was done:'}.get(f['kind'], 'see'),
            number(f['id']), number(f['id'])))
    person, open_ = r['kind'] in NOTES, r['follow'] and not any(f['kind'] == 'done' for f in mine)
    if r['follow']:
        tags = pill('FOLLOW-UP OPEN', 'warn') if open_ else pill('FOLLOW-UP DONE', 'good')
    if r['kind'] == 'fault':
        foot.append('<a class="small" href="/log?about=%d#write">WRITE WHAT WAS DONE</a>' % r['id'])
    if person:
        foot.append('<a class="small" href="/log?fix=%d#write">CORRECT IT</a>' % r['id'])
        if open_:
            foot.append('<a class="small" href="/log?done=%d#write">CLOSE THE FOLLOW-UP</a>' % r['id'])
    return ('<div class="card ent%s"><div class="e1"><span class="ser">%s</span>%s<b>%s</b>%s%s</div>'
            '<div class="et mut">%s</div><div class="e2">%s</div>%s</div>' % (
                ' person' if person else '', number(r['id']), pill(tag, css), esc(name_of(st, r['machine'])),
                '<span class="mut">press %d</span>' % r['press'] if r['press'] else '', tags, full(r['at']),
                marked(r['text'], words), '<div class="e3 mut">%s</div>' % ' '.join(
                    '<span>%s</span>' % f for f in foot) if foot else ''))


def log_page(st, db, cfg, now, q, who, saved=None, error='', draft=None):
    """every entry but the calls for help: those are in Plasti-Page's own log. The database has them for MONITOR and the
    reports"""
    asked, args = search(st, q)
    where = asked + ' AND NOT ' + CALLS
    total = db.execute('SELECT count(*) FROM log e WHERE NOT ' + CALLS).fetchone()[0]
    found = db.execute('SELECT count(*) FROM log e WHERE ' + where, args).fetchone()[0]
    rows, more = a_page(db, where, args, q, '/log')
    refs, ids = {}, [r['id'] for r in rows]
    for f in db.execute('SELECT id, ref, kind, who FROM log WHERE ref IN (%s) ORDER BY id' % ','.join('?' * len(ids)),
                        ids):
        refs.setdefault(f['ref'], []).append(f)
    words = words_of(q.get('q', ''))
    keys = machines(st, cfg)
    keys += [r[0] for r in db.execute('SELECT DISTINCT machine FROM log WHERE machine IS NOT NULL') if r[0] not in keys]
    pick = options([('', 'Any machine'), ('-', 'Whole floor')] + [(k, name_of(st, k)) for k in keys], q.get('m', ''))
    kinds = options([(k, t) for k, t, _ in SHOW], q.get('k', ''))
    find = ('<form class="find" method="get" action="/log"><input name="q" class="wide" value="%s" aria-label="Search" '
            'placeholder="Any word, press 27, N-000123, a name"><select name="m" aria-label="Machine">%s</select>'
            '<select name="k" aria-label="Kind">%s</select><input type="date" name="from" value="%s" aria-label="From">'
            '<input type="date" name="to" value="%s" aria-label="To"><button class="do">SEARCH</button></form>' % (
                esc(q.get('q', '')), pick, kinds, esc(q.get('from', '')), esc(q.get('to', ''))))
    said = '<div class="box ok">Saved as %s.</div>' % number(saved) if saved else ''
    silent_ = {r[0] for r in db.execute('SELECT machine FROM stream WHERE heard<?', (now - S.QUIET_S,))}
    listed = ''.join(entry(st, r, refs, words, now, silent_) for r in rows)
    if not rows:                                          # (a call has a number too, so somebody may look for it here)
        call = q.get('k') == 'calls' or db.execute('SELECT 1 FROM log e WHERE %s AND %s LIMIT 1' % (asked, CALLS),
                                                   args).fetchone()
        listed = '<div class="card">Nothing found.%s</div>' % (
            ' The calls for help are in Plasti-Page\'s log.' if call else '')
    title = 'FOLLOW-UPS' if q.get('k') == 'open' else 'LOG'
    left = '<div class="col grow"><div class="t">%s</div>%s%s<div class="mut">%s of %s, newest first.</div>%s%s</div>'
    left %= (title, find, said, format(found, ','), count(total, 'entry', 'entries'), listed, more)
    return page(cfg, title, who, left + write_form(st, db, cfg, now, q, who, error, draft or {}), now)


def write_form(st, db, cfg, now, q, who, error, draft):
    """the form beside the log: a new entry, a correction, a follow-up that is done, or what was done about a fault"""
    ref, what = None, 'WRITE AN ENTRY'
    for k in ('fix', 'done', 'about'):
        n = draft.get(k) or q.get(k, '')
        if n.isdigit() and len(n) < 12:
            ref = db.execute('SELECT * FROM log WHERE id=?', (int(n),)).fetchone()
            if ref and (ref['kind'] == 'fault' if k == 'about' else ref['kind'] in NOTES):
                what = {'fix': 'CORRECT ', 'done': 'CLOSE ', 'about': 'WHAT WAS DONE ABOUT '}[k] + number(ref['id'])
                break
            ref = None
    body = '<div class="box">%s</div>' % esc(error) if error else ''
    if ref:
        body += ('<div class="box">%s</div><input type="hidden" name="%s" value="%d"><div class="mut">%s</div>' % (
            ('<b>%s, %s</b><br>' % (esc(name_of(st, ref['machine'])), moment(ref['at'], now)) if k == 'about' else '')
            + esc(ref['text']), k, ref['id'], {
                'fix': 'The old entry stays as it is. This one points at it.',
                'done': 'Say what was done. The entry stays; this one closes it.',
                'about': 'Say what was repaired or changed. The month\'s report then says whether it helped.'}[k]))
    else:
        body += ('<label for="w-m">Machine</label><select id="w-m" name="machine" class="full">%s</select>'
                 '<label for="w-k">Kind</label><select id="w-k" name="kind" class="full">%s</select>' % (
                     options([('', 'The whole floor')] + [(k, name_of(st, k)) for k in machines(st, cfg)],
                             draft.get('machine', q.get('m', ''))), options(WRITE, draft.get('kind'))))
    body += '<label for="w-t">%s</label><textarea id="w-t" name="text" rows="7" maxlength="%d" required>%s' % (
        'What is right' if ref and k == 'fix' else 'What was done', MOST, esc(draft.get('text', ''))) + '</textarea>'
    if not ref or k == 'about':
        body += ('<label class="tick"><input type="checkbox" name="follow" value="1"%s>It needs a follow-up: keep it on '
                 'MONITOR until somebody closes it</label>' % (' checked' if draft.get('follow') else ''))
    label = '' if ref else '<div class="t next">TOTE LABEL PROBLEM</div><div class="card">%s</div>' % label_form(
        st, cfg, who, draft.get('machine', q.get('m', '')))
    return ('<div class="col form" id="write"><div class="t">%s</div><div class="card">'
            '<form method="post" action="/log">%s<button class="do all">SIGN AS %s AND SAVE</button><div class="mut '
            'tiny mid">A saved entry can\'t be changed. A correction is a new entry.</div></form></div>%s</div>' % (
                what, body, esc(who['name'].upper()), label))


def label_form(st, cfg, who, machine, back='log'):
    return ('<form method="post" action="/log" class="ready"><input type="hidden" name="back" value="%s"><label '
            'for="l-m">Machine</label><select id="l-m" name="machine" class="full">%s</select>%s<div class="mut tiny '
            'mid">One tap saves it, signed as %s.</div></form>' % (
                back, options([('', 'Pick the machine')] + [(k, name_of(st, k)) for k in machines(st, cfg)], machine),
                ''.join('<button class="small" name="label" value="%d">%s</button>' % x for x in enumerate(LABELS)),
                esc(who['name'])))


# -------------------------------------------------------------------------------------------------------- VERSION INFO
def parts(version):                                       # v18.10 is newer than v18.9
    return [int(x) for x in version.lstrip('v').split('.')]


def version_page(st, db, cfg, now, who):
    rows, streams = '', {}
    for s in db.execute('SELECT * FROM stream ORDER BY heard'):
        streams[s['machine']] = s
    has = dict(db.execute("SELECT machine, text FROM (SELECT machine, text, max(id) FROM log WHERE kind='version' "
                          'GROUP BY machine)').fetchall())
    behind = known = 0
    ahead = []
    keys = machines(st, cfg)
    for k in keys:
        t, s = st.tables[k], streams.get(k)
        v = has[k].split()[2] if k in has else None
        new = t['plc']
        older = bool(v and new and parts(v) < parts(new))
        known += bool(v)
        behind += older
        newest = pill(new + ' BUILT, NOT LOADED YET', 'warn') if older else (
            '<span class="mut">%s</span>' % esc(new or '-'))
        if v and new and parts(v) > parts(new):
            ahead.append('%s: its PLC has %s, and the list on this laptop is from %s. Newer alarms may have no words '
                         'yet: bring the dashboard up to date.' % (t['name'], v, new))
        heard = s['heard'] if s else None
        rows += '<tr><td><b>%s</b></td><td class="n"><b>%s</b></td><td>%s</td><td class="n">%s</td></tr>' % (
            esc(t['name']), esc(v or '-'), newest,
            'never' if heard is None else 'now' if now - heard <= S.QUIET_S else moment(heard, now))
    boards, odd = '', ahead
    for b in db.execute('SELECT * FROM board ORDER BY id'):
        mine = [s for s in streams.values() if s['board'] == b['id']]
        names = ', '.join(sorted((name_of(st, s['machine']) if s['machine'] in st.tables else '?') + (
            '' if s['pin'] == 1 else ' (input %d)' % s['pin']) for s in mine)) or 'no PLC heard yet'
        quiet = now - b['seen'] > S.QUIET_S
        boards += ('<tr><td><b>%s</b><div class="mut">%s</div></td><td class="n">%s</td><td class="n">%s dBm</td><td '
                   'class="n">%s</td><td class="n">%s</td><td class="n">%s</td></tr>' % (
                       esc(b['id']), esc(names), esc(b['fw']), b['rssi'], format(b['waiting'], ','),
                       format(b['lost'], ','), pill('SILENT SINCE ' + moment(b['seen'], now).upper(), 's-no-signal')
                       if quiet else 'now'))
    for s in db.execute('SELECT * FROM stream ORDER BY src'):
        if s['machine'] == s['src'] or s['machine'] not in st.tables:
            said = S.Stream(s['board'], s['pin'], None, 0, 0, 0, s['memo']).cell.program
            other = st.by_id.get(said)
            odd.append('Board %s, input %d: %s' % (s['board'], s['pin'], (
                'its PLC has not said yet which machine it is.' if said is None else
                'its PLC says it is %s, and so does another board. Is the right program loaded in it?' %
                name_of(st, other) if other else
                'its PLC says program number %d, which this laptop has no list for.' % said)))
        elif not s['sure']:
            odd.append('Board %s: taken for %s by its name, its PLC has not said so yet.' % (
                s['board'], name_of(st, s['machine'])))
        if s['junk']:
            odd.append('Board %s, input %d: %s that made no sense.' % (
                s['board'], s['pin'], count(s['junk'], 'message')))
    left = ('<div class="col about"><div class="t">VERSION INFO</div><div class="card"><div class="mut"><b>P833 '
            'PLASTI-DASH</b></div><div class="v1">%s</div><div class="v2">%s</div>'
            '<div class="mut">CREDITS</div><div class="v4">Ethan Brady</div>'
            '<div class="v4">Ryan Raikes</div></div></div>' % (
                esc(cfg['version']), esc(cfg['dated'])))
    right = ('<div class="col grow"><div class="t">PLC PROGRAM IN EACH MACHINE<span class="tr">%s</span></div>'
             '<div class="card scroll"><table class="vt"><tr><th>Machine</th><th class="n">In the machine</th>'
             '<th>Newest built</th><th class="n">Last heard</th></tr>%s</table><div class="mut tiny">Each PLC sends its '
             'own version, so this is what is in the machine, not what should be.</div></div>' % (
                 '%d of %d not on the newest' % (behind, known) if known else 'none heard yet', rows))
    boards = ('<table class="vt bo"><tr><th>Board</th><th class="n">Program</th><th class="n">Wi-Fi</th>'
              '<th class="n">Waiting</th><th class="n">Lost</th><th class="n">Last heard</th></tr>%s</table>' % boards
              if boards else 'No board heard yet.')
    right += '<div class="t next">BOARDS</div><div class="card scroll">%s</div>' % boards
    if odd:
        right += '<div class="t next">TO LOOK AT</div><div class="card">%s</div>' % ''.join(
            '<div class="row"><div>%s</div></div>' % esc(o) for o in odd)
    return page(cfg, 'VERSION INFO', who, left + right + '</div>', now)
