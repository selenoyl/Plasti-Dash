"""The pages over time: REPORTS with the graphs, AUDITS and SHIFT NOTE. By Ethan Brady & Ryan Raikes, 23 Dec 2026.

The figures are p833_dash_report's; here they get the HMIs' look. All three are behind the sign-in: people's names are on
two of them. A graph says what a bar stands for when one points at it, and has its numbers beside it or in a table.
Python's own library only, 3.6 or newer.
"""
import csv
import datetime
import io
import re
from urllib.parse import urlencode

import p833_dash_pages as P
import p833_dash_report as R
import p833_dash_store as S
import p833_dash_wire as W

esc, pill = P.esc, P.pill
DOWN = S.STATUSES.index('FAULT')
MESES = ('ENERO', 'FEBRERO', 'MARZO', 'ABRIL', 'MAYO', 'JUNIO', 'JULIO', 'AGOSTO', 'SEPTIEMBRE', 'OCTUBRE', 'NOVIEMBRE',
         'DICIEMBRE')
PALE, DEEP, INK = (226, 235, 246), (15, 63, 128), (16, 30, 56)                # the hours' blue, from none to the most
LOST = (('FAULT', 'Down with a fault'), ('WAITING', 'Waiting: no parts, or nobody at it'), ('MANUAL', 'Key in Manual'),
        ('AUDIT LATE', 'Held for an audit'), ('RED RABBIT', 'Red Rabbit runs'))
WORDS = {'HOLDING': 's-running', 'NO CHANGE': 's-waiting', 'WORSE': 's-fault', 'TOO SOON': 'calm'}
WRONG = (3, 4, 7, 8, 11, 19, 22, 23, 24)                  # the log's lines that are a problem whatever they say
SILENT = 'Nothing was heard from any machine.'
BACK = ((7, 'Last 7 days'), (28, 'Last four weeks'), (91, 'Last three months'), (365, 'Last year'))


# --------------------------------------------------------------------------------------------------------- small things
def a_day(text):
    return datetime.date(*(int(x) for x in text.split('-')))


def span(first, after, month='%B'):
    """a week or a month in words: '14 to 20 December 2026', 'December 2026'"""
    last = after - R.DAY
    if first.day == after.day == 1:
        return first.strftime(month + ' %Y')
    a = str(first.day) + (first.strftime(' ' + month) if first.month != last.month else '') + (
        first.strftime(' %Y') if first.year != last.year else '')
    return '%s to %d %s' % (a, last.day, last.strftime(month + ' %Y'))


def hours(s):
    return '%.1f' % (s / 3600.0)


def change(now, before, unit, than, bad=True, digits=1):  # bad: more of it is worse
    d = round(now, digits) - round(before, digits)
    if unit == ' points' and abs(d) == 1:
        unit = ' point'
    if abs(d) < .5 * 10 ** -digits:
        return '<span class="mut">the same as %s</span>' % than
    return '<span class="%s">%s</span> %s%s %s than %s' % (
        'up' if (d > 0) == bad else 'dn', '&#9650;' if d > 0 else '&#9660;', format(abs(d), ',.%df' % digits), unit,
        'more' if d > 0 else 'less', than)


def columns(rows, css=''):
    """little columns side by side: [(value or None, is it one of this report's, what it says when pointed at)]"""
    top = max([v for v, _, _ in rows if v] + [1e-9])
    return '<div class="wk %s">%s</div>' % (css, ''.join('<div title="%s"><i%s style="height:%.1f%%"></i></div>' % (
        esc(say), ' class="me"' if me else '', 0 if v is None else max(3.0, 100.0 * v / top)) for v, me, say in rows))


def light(rgb):                                           # how bright a color is, 0 to 1
    v = [x / 255.0 for x in rgb]
    v = [x / 12.92 if x <= .04045 else ((x + .055) / 1.055) ** 2.4 for x in v]
    return .2126 * v[0] + .7152 * v[1] + .0722 * v[2]


# ------------------------------------------------------------------------------------------------------------- REPORTS
def tiles(d, than):
    """five numbers, each with its weeks behind it and how far it is from the time before"""
    x, was, weekly = d['short'], d['was'], d['weeks']
    want = (('Down time, all presses', lambda y: y['down'] / 3600.0, '%.1f', 'h', ' h', True, 1),
            ('Run time', lambda y: y['run'], '%d', '%', ' points', False, 0),
            ('Good parts', lambda y: y['good'], '%d', '', '', False, 0),
            ('Calls for help', lambda y: y['calls'], '%d', '', '', True, 0),
            ('Audits late', lambda y: y['late'], '%d', 'of %s' % format(x['due'], ','), '', True, 0))
    out = ''
    for name, f, form, unit, short, bad, digits in want:
        v, before = f(x), f(was) if was else None
        shown = '-' if v is None else form % v if '.' in form else format(v, ',')
        rows = []
        for k, me, y in weekly:
            y = f(y) if y else None
            week = '%s: ' % span(*R.bounds([], k)[2:], month='%b')
            rows.append((y, me, week + ('nothing heard' if y is None else (form % y if '.' in form else format(y, ','))
                                        + (' ' + unit.split(' ')[0] if unit in ('h', '%') else ''))))
        out += '<div class="card tl"><div class="lb">%s</div><div class="v">%s<small>%s</small></div>%s<div>%s</div>' % (
            name, shown, unit if v is not None else '', columns(rows), (
            '<span class="mut">nothing before it to compare</span>' if before is None or v is None else
            change(v, before, short, than, bad, digits))) + '</div>'
    return '<div class="tiles">%s</div>' % out


def ranked(d, by):
    """the worst presses, the worst first: hours down or how often"""
    month, f = d['id'][0] == 'M', d['figures']
    worth = (lambda sec, stops: stops) if by == 'stops' else lambda sec, stops: sec
    was = {(m, p): worth(s, n) for m, p, s, n in d['was']['by']} if d['was'] else {}
    rows = sorted((c for c in f['cells'] if R.there(c['sec']) >= 60 or c['stops']),
                  key=lambda c: (-worth(c['sec'][DOWN], c['stops']), -c['sec'][DOWN], c['name']))
    top = max([worth(c['sec'][DOWN], c['stops']) for c in rows] + [was.get((c['m'], c['press']), 0) for c in rows] + [1])
    most = max([s for _, _, y in d['weeks'] for _, _, s, _ in (y['by'] if y else ())] + [1])
    out = ''
    for i, c in enumerate(rows, 1):
        key, down = (c['m'], c['press']), c['sec'][DOWN]
        v, old = worth(down, c['stops']), was.get((c['m'], c['press']))
        say = '%s h down in %s' % (hours(down), P.count(c['stops'], 'stop'))
        tick = '<u style="left:%.1f%%" title="%s: %s"></u>' % (100.0 * old / top, 'before', old if by == 'stops' else
                                                               hours(old) + ' h') if old is not None else ''
        more = ''
        if month:
            there = R.there(c['sec'])
            week = []
            for k, me, y in d['weeks']:
                s = next((s for m, p, s, _ in y['by'] if (m, p) == key), 0) if y else None
                week.append((s, me, '%s: %s' % (span(*R.bounds([], k)[2:], month='%b'), 'nothing heard' if s is None else
                                                hours(s) + ' h down')))
            week.append((most, False, ''))                # (one scale for all of them: the most is there, unseen)
            more += '<td class="n of">%s</td>' % ('%.1f%%' % (100.0 * down / there) if there else '-')
            more += '<td class="n ns">%d</td><td class="w8">%s</td>' % (c['stops'], columns(week, 'mini'))
        else:
            x = 0 if old is None else v - old if by == 'stops' else round(v / 3600.0, 1) - round(old / 3600.0, 1)
            text = '-' if old is None else '=' if abs(x) < .05 else '<span class="%s">%s</span> %s' % (
                'up' if x > 0 else 'dn', '&#9650;' if x > 0 else '&#9660;', ('%d' if by == 'stops' else '%.1f') % abs(x))
            more = '<td class="n of">%s</td><td class="n ns">%d</td>' % (text, c['stops'])
        out += ('<tr><td class="no">%d</td><td class="n pr"><b>%s</b></td><td class="nm2">%s</td><td class="n hr"><b>%s'
                '</b></td><td class="pbc" title="%s"><div class="pb"><i class="bar" style="width:%.1f%%"></i>%s</div>'
                '</td>%s<td class="f">%s</td></tr>' % (
                    i, c['press'] or '-', esc(c['name']), v if by == 'stops' else hours(v), say, 100.0 * v / top, tick,
                    more, esc(c['faults'][0][3]) if c['faults'] else '<span class="mut">no fault</span>'))
    cols = ('<th class="n">Of its time</th><th class="n">Stops</th><th>Eight weeks</th>' if month else
            '<th class="n">Change</th><th class="n">Stops</th>')
    link = '<a class="small%s" href="/reports?%s">%s</a>'
    pick = ''.join(link % (' on' if by == k else '', esc(urlencode({'id': d['id'], 'by': k})), t)
                   for k, t in (('hours', 'BY HOURS DOWN'), ('stops', 'BY STOPS')))
    key = '<span class="tr"><u class="key"></u> %s</span>' % before_words(d) if was else ''
    return ('<div class="card rank%s"><div class="t">WORST PROBLEM PRESSES%s</div><div class="noprint pick">%s</div>'
            '<table class="rk"><tr class="h"><th></th><th class="n">Press</th><th>Machine</th><th colspan="2">%s</th>%s'
            '<th>What cost the most</th></tr>%s</table></div>' % (
                ' stops' if by == 'stops' else '', key, pick, 'Stops' if by == 'stops' else 'Hours down', cols, out)
            ) if rows else (
                    P.card('WORST PROBLEM PRESSES', '', P.nothing(SILENT), 'rank'))


def before_words(d):                                      # what a report is held against
    first = a_day(d['first'])
    return ('the week before' if d['id'][0] == 'W' else (first - R.DAY).strftime('%B')) + (
        ' by now' if d['so_far'] else '')


def costs(d, most=5):                                     # the faults that cost the most, over every machine
    all_ = {}
    for c in d['figures']['cells']:
        for n, s, k, en, _ in c['faults']:
            x = all_.setdefault((c['m'], n), [0, 0, en, c['name']])
            x[0], x[1] = x[0] + s, x[1] + k
    rows = sorted(all_.values(), key=lambda x: -x[0])[:most]
    return ''.join('<div class="cost"><div class="bl"><b>%s</b> <span class="mut">%s, %s</span></div><div class="br">'
                   '<i class="bar" style="--k:%.3f"></i><b>%s h</b></div></div>' % (
                       esc(en), esc(name), P.count(k, 'time'), s / float(rows[0][0] or 1), hours(s))
                   for s, k, en, name in rows) or P.nothing('No fault.' if d['figures']['cells'] else SILENT)


def heat(d):
    """hours down by day and shift, one blue from light to dark"""
    f, first = d['figures'], a_day(d['first'])
    v = {(a_day(x[0]), x[1]): x[2:] for x in f['lost']}
    most = max([x[0] for x in v.values()] + [1])
    days = [first + R.DAY * i for i in range((a_day(d['after']) - first).days)]
    out = '<div class="h"></div>' + ''.join('<div class="h">%s %d</div>' % (x.strftime('%a'), x.day) for x in days)
    for i, name in enumerate(f['shifts']):
        out += '<div class="l">%s</div>' % esc(name)
        for x in days:
            if (x, i) not in v:
                out += '<div></div>'
                continue
            down, ran = v[x, i]
            if down + ran < 60:
                out += '<div class="off">%s</div>' % ('not run' if f['cells'] else '-')
                continue
            rgb = [round(a + (b - a) * down / most) for a, b in zip(PALE, DEEP)]
            white = 1.05 / (light(rgb) + .05) > (light(rgb) + .05) / (light(INK) + .05)
            out += '<div style="background:rgb(%d,%d,%d)%s" title="%s, %s %d: %s h down, %s h run">%s</div>' % (
                rgb[0], rgb[1], rgb[2], ';color:#fff' if white else '', esc(name), x.strftime('%a'), x.day, hours(down),
                hours(ran), hours(down))
    return '<div class="heat" style="grid-template-columns:auto repeat(%d, minmax(0, 1fr))">%s</div>' % (len(days), out)


def by_shift(d):                                          # audits, Red Rabbits and totes, a line a shift
    f, out = d['figures'], ''
    for name, due, late, longest, off, rr, rlate, failed, skipped, tote in f['audits']:
        out += '<tr><td><b>%s</b></td>%s</tr>' % (esc(name), ''.join('<td class="n">%s</td>' % x for x in (
            due, '<b>%d</b>' % late if late else 0, R.said(longest * 60) if longest else '-', off, rr, rlate,
            '<b>%d</b>' % failed if failed else 0, skipped, tote)))
    held = R.total(f, 'AUDIT LATE')
    note = 'Machines stood held for %s h, for an audit or a Red Rabbit. That is not in the hours down.' % hours(held)
    return ('<div class="scroll"><table class="vt sm"><tr><th></th><th class="n">Audits due</th><th class="n">Late</th>'
            '<th class="n">Longest</th><th class="n">Count off</th><th class="n">Red Rabbits</th><th class="n">Late</th>'
            '<th class="n">Failed</th><th class="n">Skipped</th><th class="n">Tote No</th></tr>%s</table></div>%s' % (
                out, '<div class="mut tiny">%s</div>' % note if held >= 360 else ''))


def went(d):                                              # where the time went that they were there and did not run
    f = d['figures']
    sec = [(R.total(f, w), w, text) for w, text in LOST]
    whole = sum(s for s, _, _ in sec)
    if whole < 60:
        return P.nothing('Nothing was lost.' if f['cells'] else SILENT), ''
    bar = ''.join('<div class="%s" style="flex:%.4f" title="%s: %s h">%s</div>' % (
        P.css_of(w), s / float(whole), text, hours(s), hours(s) + ' h' if s > .09 * whole else '')
        for s, w, text in sec if s >= 60)
    legend = ''.join('<span><i class="%s"></i>%s <b>%s h</b></span>' % (P.css_of(w), text, hours(s))
                     for s, w, text in sec if s >= 60)
    return '<div class="seg">%s</div><div class="leg">%s</div>' % (bar, legend), '%s h not running' % format(
        int(round(whole / 3600.0)), ',')


def fixed(d):                                             # did the fix work
    rows = d['fixes']
    top = max([max(x['old'], x['new'] or 0) for x in rows] + [.01])
    out = ''
    for x in rows:
        bar = ''.join('<div title="%s the fix: down %.1f h of every 100"><i class="%s" style="width:%.1f%%"></i>%s</div>'
                      % (t, v or 0, css, 78.0 * (v or 0) / top, '-' if v is None else '%.1f' % v)
                      for t, v, css in (('Before', x['old'], 'was'), ('After', x['new'], 'bar')))
        out += ('<div class="fx"><div class="w"><b>%s</b><br><span class="mut">%s, %s, <a href="/log?q=%s&amp;k=all">%s'
                '</a>%s: %s</span></div><div class="p">%s</div>%s</div>' % (
                    esc(x['fault']), esc(x['name']), P.date(x['at'], '* %b'), P.number(x['note']), P.number(x['note']),
                    ' (the last of %d)' % x['times'] if x['times'] > 1 else '', esc(x['text']), bar,
                    pill(x['word'], WORDS[x['word']])))
    return out + ('<div class="mut tiny">Hours down with that fault, of every 100 the machine was there: four weeks '
                  'before the fix, and since. HOLDING is under half of what it was.</div>' if rows else
                  '<div class="mut">No repair was written on a fault. In LOG, a fault has WRITE WHAT WAS DONE under it: '
                  'with that, this card says whether it helped.</div>')


def numbers(d):                                           # the weeks behind the small columns, as a table
    out = ''
    for k, me, y in reversed(d['weeks']):
        week = '<td>%s</td>' % span(*R.bounds([], k)[2:], month='%b')
        cells = [hours(y['down']), y['stops'], '-' if y['run'] is None else '%d%%' % y['run'], format(y['good'], ','),
                 y['calls'], '%d of %d' % (y['late'], y['due'])] if y else ['-'] * 6
        out += '<tr%s>%s%s</tr>' % (' class="me"' if me else '', week, ''.join('<td class="n">%s</td>' % c
                                                                               for c in cells))
    return ('<details class="card num"><summary>THE WEEKS IN NUMBERS</summary><div class="scroll"><table class="vt sm">'
            '<tr><th>Week</th><th class="n">Hours down</th><th class="n">Stops</th><th class="n">Run time</th><th '
            'class="n">Good parts</th><th class="n">Calls</th><th class="n">Audits late</th></tr>%s</table></div>'
            '</details>' % out)


def strip(d):
    """the worst press in one line, English and Spanish, as on MONITOR"""
    rows = sorted(d['figures']['cells'], key=lambda c: -c['sec'][DOWN])
    if not rows:
        return ('<div class="strip"><div>NOTHING WAS HEARD FROM ANY MACHINE</div><p>Sin datos de ninguna '
                'm\u00e1quina</p></div>')
    if rows[0]['sec'][DOWN] < 60:
        return '<div class="strip"><div>NO PRESS WAS DOWN</div><p>Ninguna prensa parada</p></div>'
    c, month, first = rows[0], d['id'][0] == 'M', a_day(d['first'])
    n, s, _, en, es = c['faults'][0]
    said = '%s%s, %s HOURS DOWN' % ('PRESS %d, ' % c['press'] if c['press'] else '', esc(c['name'].upper()),
                                    hours(c['sec'][DOWN]))
    dicho = '%s%s, %s HORAS PARADA' % ('PRENSA %d, ' % c['press'] if c['press'] else '', esc(c['name'].upper()),
                                       hours(c['sec'][DOWN]))
    return '<div class="strip"><div>WORST %s: %s. %s: %s h.</div><p>LA PEOR DE %s: %s. %s: %s h.</p></div>' % (
        'IN ' + first.strftime('%B').upper() if month else 'THIS WEEK' if d['so_far'] else 'OF THE WEEK', said, esc(en),
        hours(s), MESES[first.month - 1] if month else 'LA SEMANA', dicho, esc(es), hours(s))


def quiet(d):                                             # what nobody heard is said, not left out
    rows = sorted(((c['quiet'], c['name']) for c in d['figures']['cells'] if c['quiet'] >= 1800), reverse=True)
    late = d['begun'] is not None and d['begun'] > d['figures']['from'] + 3600
    out = 'The dashboard heard its first machine on %s: what was before is not in it. ' % P.full(d['begun']) * late
    if rows:
        out += 'Unplugged or not heard: %s%s. What they did then is in no number here.' % (
            ', '.join('%s %s' % (esc(n), R.said(s)) for s, n in rows[:4]), ' and %d more' % (len(rows) - 4)
            if len(rows) > 4 else '')
    return '<div class="mut tiny">%s</div>' % out if out else ''


def of_id(st, db, cfg, now, q):
    """the report that is asked for: as it was issued, or worked out now. ValueError: there is no such one"""
    shifts, key = cfg['shifts'], q.get('id', '')
    have = R.listed(db)
    key = key or next((k for k in have if k[0] == 'W'), 'week')
    if key in ('week', 'month'):
        key = R.key_of(key[0].upper(), R.shift_at(shifts, now)[3])
    d = None if q.get('again') else R.kept(db, key)
    return d or R.report(st, db, shifts, key, now), have


def reports_page(st, db, cfg, now, q, who):
    d, have = of_id(st, db, cfg, now, q)
    month, first, after = d['id'][0] == 'M', a_day(d['first']), a_day(d['after'])
    by = 'stops' if q.get('by') == 'stops' else 'hours'
    old = [(k, span(*R.bounds([], k)[2:], month='%b')) for k in have]
    run = [(R.key_of(k, R.shift_at(cfg['shifts'], now)[3]), t) for k, t in (('W', 'This week so far'),
                                                                            ('M', 'This month so far'))]
    pick = P.options(run, d['id']) + ''.join('<optgroup label="%s">%s</optgroup>' % (t, P.options(
        [x for x in old if x[0][0] == k], d['id'])) for k, t in (('W', 'Weeks'), ('M', 'Months')) if any(
            x[0][0] == k for x in old))
    if d['id'] not in dict(run + old):                    # (over, and issued within five minutes)
        pick = P.options([(d['id'], span(first, after, '%b'))], d['id']) + pick
    find = ('<form class="find noprint" method="get" action="/reports"><select name="id" aria-label="Report">%s</select>'
            '<button class="do">SHOW</button><button type="button" class="do" data-print>PRINT</button>'
            '<a class="do" href="/reports.csv?%s">FOR EXCEL</a></form>' % (pick, esc(urlencode(dict(
                {'id': d['id']}, **({'again': 1} if q.get('again') else {}))))))
    if d.get('issued'):
        said = 'Report %s, issued %s' % (d['id'], P.date(d['issued'], '%a * %b %Y, ') + P.clock(d['issued']))
        more = '<a href="/reports?%s">Work it out again</a>' % esc(urlencode({'id': d['id'], 'again': 1}))
    elif q.get('again') and d['id'] in have:
        said = 'Report %s, worked out again just now' % d['id']
        more = 'It has what came in late, and today\'s shifts and words. <a href="/reports?%s">The one that was issued' \
               '</a> stays as it is.' % esc(urlencode({'id': d['id']}))
    else:
        said = '%s so far, up to %s' % (d['id'], P.moment(now, now)) if d['so_far'] else '%s, not issued yet' % d['id']
        more = 'It is issued five minutes after it is over, and stays as it is from then on.'
    than = before_words(d)
    lost, title = went(d)
    most = P.card('WHAT COST THE MOST', 'all presses', costs(d))
    side = (P.card('DID THE FIX WORK?', '', fixed(d), 'rank') + most if month else
            most + P.card('WHEN THE HOURS WERE LOST', 'hours down', heat(d)))
    side += P.card('WHERE THE TIME WENT', title, lost)
    body = ('<div class="col grow rep"><div class="t">%s<span class="tr">%s</span></div>%s<div class="range">%s</div>'
            '<div class="mut tiny noprint">%s</div>%s<div class="rows"><div>%s%s%s%s</div><div>%s</div></div>%s</div>'
            % (
                'MONTHLY REPORT' if month else 'WEEKLY REPORT', said, find, span(first, after), more,
                tiles(d, than), ranked(d, by), quiet(d), P.card('AUDITS, RED RABBITS AND TOTES', '', by_shift(d)),
                numbers(d), side, strip(d)))
    return P.page(cfg, 'REPORTS', who, body, now)


def report_csv(st, db, cfg, now, q):
    """a line a press, for a spreadsheet: (the file's name, its text)"""
    d, _ = of_id(st, db, cfg, now, q)
    f = io.StringIO()
    w = csv.writer(f)
    w.writerow(['report', 'from', 'to', 'press', 'machine', 'hours down', 'stops', 'what cost the most', 'hours of it',
                'run time %'] + ['hours ' + s.lower() for s in S.STATUSES if s != 'FAULT'] + [
                    'hours not heard', 'good parts', 'rejects', 'calls for help', 'audits due', 'audits late'])
    for c in sorted(d['figures']['cells'], key=lambda c: -c['sec'][DOWN]):
        run = S.share(dict(zip(S.STATUSES, c['sec'])))
        n = c['faults'][0] if c['faults'] else (0, 0, 0, '', '')
        w.writerow([d['id'], d['first'], (a_day(d['after']) - R.DAY).isoformat(), c['press'] or '', c['name'],
                    hours(c['sec'][DOWN]), c['stops'], n[3], hours(n[1]), '' if run is None else run] + [
                        hours(s) for s, name in zip(c['sec'], S.STATUSES) if name != 'FAULT'] + [
                            hours(c['quiet']), c['good'], c['rejects'], c['calls'], c['due'], c['late']])
    return 'P833_%s.csv' % d['id'], '\ufeff' + f.getvalue()                    # (with it Excel reads the letters right)


# -------------------------------------------------------------------------------------------------------------- AUDITS
def tags(r, mark):
    """what a line of an audit log comes to: [(words, color)]"""
    n, off, late = r['n'], r['a'] != r['b'], mark.get('late')
    much = '%s LATE' % R.said(late * 60).upper() if late else 'LATE'
    if n in (1, 3):
        count = 'TOTE COUNT OFF' if n == 3 else 'COUNT OFF'
        if late is not None:
            return [(much + (', ' + count if off or n == 3 else ''), 's-audit-late')]
        if off or n == 3:
            return [(count, 'warn')]
        return [('ON TIME', 'good')] if W.read(r['wire'])['slot'] else [('COUNTED', 'calm')]
    if n == 4:
        return [('LATE: HOLDING NOW' if mark.get('held') else 'LATE', 's-audit-late')]
    if n == 21:
        return [('RED RABBIT ' + much, 's-audit-late')] if late else [('RED RABBIT PASSED', 'good')]
    if n in (11, 26, 27):
        return [('TURNED OFF', 's-manual')] if n == 11 or not r['a'] else [('TURNED ON', 'calm')]
    return [{5: ('NO PARTS', 'calm'), 6: ('NOT DUE', 'calm'), 7: ('SKIPPED', 's-manual'), 8: ('SKIPPED', 's-manual'),
             19: ('SET BY HAND', 's-manual'), 20: ('RED RABBIT', 'calm'), 22: ('RED RABBIT FAILED', 's-fault'),
             23: ('RED RABBIT FAILED', 's-fault'), 24: ('RED RABBIT SKIPPED', 's-manual'), 25: ('CLEARED', 'calm'),
             28: ('CALL', 'calm')}.get(n, ('SETTING', 'calm'))]


def on_wire(digits):                                      # a line as it came over the wire, digit by digit
    names = {'line': 'number', 'event': 'what', 'slot': 'audit', 'minute': 'min', 'a': '', 'b': ''}
    out, i = '<span><b>%s</b>log line</span>' % digits[0], 1
    for name, n in W.FIELDS:
        out += '<span><b>%s</b>%s</span>' % (digits[i:i + n], names.get(name, name) or '&nbsp;')
        i += n
    return out + '<span><b>%s</b>check</span>' % digits[i:]


def signers(db, shifts, start, end):                      # {a shift's label: who signed its note}
    out = {}
    for r in db.execute("SELECT shift, who FROM log WHERE kind='shift' AND at >= ? AND at < ? ORDER BY at",
                        (start, end + 7 * 86400)):
        if r['who'] not in out.setdefault(r['shift'], []):
            out[r['shift']].append(r['who'])
    return out


def audits_page(st, db, cfg, now, q, who, saved=None):
    shifts, days = cfg['shifts'], int(q['d']) if q.get('d') in ('7', '28', '91', '365') else 28
    start, all_ = S.midnight(now - (days - 1) * 86400), q.get('k') == 'all'
    marks = R.audits(st, db, start, now + 1, now)[3]
    where, args = P.search(st, {'q': q.get('q', ''), 'm': q.get('m', ''), 'k': 'all'})
    where += " AND e.kind IN ('line', 'label') AND e.at >= ?"
    args.append(start)
    if not all_:                                          # (our own numbers, so they can stand in the question itself)
        late = ','.join(str(i) for i, x in marks.items() if x.get('late') or x.get('held')) or '0'
        where += (" AND (e.kind = 'label' OR e.n IN (%s) OR e.n = 1 AND e.a <> e.b OR e.n = 26 AND e.a = 0 OR e.id IN "
                  '(%s))' % (','.join(str(n) for n in WRONG), late))
    total = db.execute("SELECT count(*) FROM log e WHERE e.kind IN ('line', 'label')").fetchone()[0]
    found = db.execute('SELECT count(*) FROM log e WHERE ' + where, args).fetchone()[0]
    rows, more = P.a_page(db, where, args, q, '/audits')
    signed, words, out = signers(db, shifts, start, now), P.words_of(q.get('q', '')), ''
    for r in rows:
        name = '<b>%s</b>%s' % (esc(P.name_of(st, r['machine'])),
                                '<span class="mut">press %d</span>' % r['press'] if r['press'] else '')
        foot = ''
        if r['kind'] == 'label':
            t, mark, wire = [('TOTE LABEL', 'warn')], {}, ''
            foot = 'Reported on this page: no PLC can see that label.'
        else:
            f, mark = W.read(r['wire']), marks.get(r['id'], {})
            t, wire = tags(r, mark), '<details class="wire"><summary>AS IT CAME OVER THE WIRE</summary><div>%s</div>' \
                                     '</details>' % on_wire(r['wire'])
            if r['n'] == 4:
                shift, _, _, day = R.shift_at(shifts, S.when(f, r['at']) - 60)
                duty = signed.get(R.label(shift, day))
                foot = 'Done %s later by %s.' % (R.said(mark['late'] * 60), esc(mark['who'])) if mark.get('who') else ''
                foot += ' The note of that shift is signed by %s.' % esc(' and '.join(duty)) if duty else ''
        out += ('<div class="au"><div class="e1">%s<span class="tags">%s</span></div><div class="ln"><span>%s</span>'
                '<b>%s</b>%s</div>%s%s</div>' % (
                    name, ''.join(pill(*x) for x in t), P.date(S.when(W.read(r['wire']), r['at']) if r['wire'] else
                                                               r['at'], '%a * %b, ') + P.clock(
                        S.when(W.read(r['wire']), r['at']) if r['wire'] else r['at']),
                    P.marked(r['who'] or '', words), P.marked(r['text'], words),
                    '<div class="mut tiny">%s</div>' % foot if foot else '', wire))
    keys = P.machines(st, cfg)
    find = ('<form class="find" method="get" action="/audits"><input name="q" class="wide" value="%s" '
            'aria-label="Search" placeholder="Any word, press 27, a name"><select name="m" aria-label="Machine">%s'
            '</select><select name="k" aria-label="Which">%s</select><select name="d" aria-label="How far back">%s'
            '</select><button class="do">SEARCH</button></form>' % (
                esc(q.get('q', '')), P.options([('', 'Any machine')] + [(k, P.name_of(st, k)) for k in keys],
                                               q.get('m')),
                P.options([('', 'Problems only'), ('all', 'Every line')], 'all' if all_ else ''),
                P.options(BACK, days)))
    left = ('<div class="col grow"><div class="t">EVERY MACHINE\'S AUDIT LOG</div>%s%s<div class="mut">%s of %s, newest '
            'first. Each line is written as the machine\'s own log writes it.</div><div class="card list">%s</div>%s'
            '</div>' % (find, '<div class="box ok">Saved as %s.</div>' % P.number(saved) if saved else '',
                        format(found, ','), P.count(total, 'line'), out or 'Nothing found.', more))
    month = now - 28 * 86400
    done, rabbits, totes, _ = R.audits(st, db, month, now + 1, now)
    people = ''.join('<tr><td><b>%s</b></td>%s</tr>' % (esc(name), ''.join('<td class="n">%s</td>' % x for x in (
        '%d%%' % round(100.0 * ok / n) if n else '-', '%s of %d' % ('<b>%d</b>' % late if late else 0, n),
        R.said(longest * 60) if longest else '-', '%d of %d' % (rlate, rr) if rr else '-', failed)))
        for name, n, ok, late, longest, rr, rlate, failed in R.by_person(done, rabbits))
    right = P.card('BY SUPERVISOR', 'last four weeks', (
        '<div class="scroll"><table class="vt sm who2"><tr><th></th><th class="n">On time</th><th class="n">Audits late'
        '</th><th class="n">Longest</th><th class="n">Red Rabbits late</th><th class="n">Failed</th></tr>%s'
        '</table></div><div class="mut tiny">The machine judges. A late audit counts for who did it in the end. A Red '
        'Rabbit is late when it is not done %d minutes after its audit. A deadline without parts does not count.'
        '</div>' % (people, R.RABBIT_MIN)) if people else P.nothing('No audit heard yet.'))
    said = dict(db.execute("SELECT text, count(*) FROM log WHERE kind='label' AND at >= ? GROUP BY text", (month,)
                           ).fetchall())
    kinds = [('The count was off', sum(1 for _ in totes))] + [(t.replace('Tote label ', '').capitalize(), said.pop(t, 0))
                                                              for t in P.LABELS]
    kinds += [('Written in words', sum(said.values()))] if said else []
    top = max([n for _, n in kinds] + [1])
    right += P.card('TOTE LABEL PROBLEMS', 'last four weeks', ''.join(
        '<div class="hb"><span>%s</span><div><i class="bar" style="width:%.1f%%"></i><b>%d</b></div></div>' % (
            t, 85.0 * n / top, n) for t, n in kinds) + (
                '<div class="mut tiny">The first comes from the PLCs: an operator said No to the count. The rest are '
                'reported here and in LOG.</div>'))
    right += P.card('REPORT A TOTE LABEL PROBLEM', '', P.label_form(st, cfg, who, q.get('m', ''), 'audits'), 'ready')
    return P.page(cfg, 'AUDITS', who, left + '<div class="col beside">%s</div>' % right, now)


# ---------------------------------------------------------------------------------------------------------- SHIFT NOTE
def shift_page(st, db, cfg, now, q, who, error='', draft=None):
    """one shift: what the machines say of it, its note, and the note before"""
    shifts, draft = cfg['shifts'], draft or {}
    t = q.get('at', '')
    t = float(t) if re.match(r'\d{9,11}\Z', t) and float(t) <= now else now
    name, a, b, day = R.shift_at(shifts, t)
    before = R.shift_at(shifts, a - 1)
    runs, said = now < b, P.shift_said(R.label(name, day))
    f = R.figures(st, db, shifts, a, b, now)
    missing = R.unsigned(db, shifts, now)
    link = '<a class="small" href="/shift?at=%d">%s</a>'
    top = '<div class="t">%s<span class="tr">%s to %s%s</span></div><div class="pick noprint">%s%s</div>' % (
        esc(said.upper()), P.clock(a), P.clock(b), ', still running' if runs else '',
        link % (before[1], 'THE ONE BEFORE'), '' if runs else link % (b, 'THE ONE AFTER')
        + '<a class="small" href="/shift">THE ONE THAT RUNS NOW</a>')
    if missing and missing[2] and missing[1] != a:
        top += ('<div class="box">The note of %s is not in yet. <a class="small" href="/shift?at=%d#write">WRITE IT'
                '</a></div>' % (esc(P.shift_said(R.label(missing[0], R.shift_at(shifts, missing[1])[3]))), missing[1]))
    if q.get('saved'):
        top += '<div class="box ok">%s</div>' % {'read': 'Noted: you have read it.', 'set': 'The shifts are set.'}.get(
            q['saved'], 'The note is saved.')
    left = top + so_far(st, f, runs)
    mine = notes(st, db, R.label(name, day))
    if mine:
        left += '<div class="t next">ITS NOTE</div>' + ''.join(signed_note(db, r, who, now) for r in mine)
    old = notes(st, db, R.label(before[0], before[3]))
    left += '<div class="t next">THE NOTE BEFORE<span class="tr">%s</span></div>' % esc(P.shift_said(R.label(
        before[0], before[3])))
    left += ''.join(signed_note(db, r, who, now) for r in old) or '<div class="card mut">Nobody signed one.</div>'
    rows = db.execute("SELECT * FROM log WHERE kind IN ('maint', 'turnover', 'label', 'done') AND at >= ? AND at < ? "
                      'ORDER BY at DESC, id DESC LIMIT 12', (a, b)).fetchall()
    if rows:
        left += '<div class="t next">WRITTEN IN THIS SHIFT</div><div class="card">%s</div>' % ''.join(
            '<div class="row"><div><b>%s</b> <span class="mut">%s, %s, %s</span><div class="pre">%s</div></div></div>'
            % (esc(P.name_of(st, r['machine'])), P.KINDS[r['kind']][0].capitalize(), P.clock(r['at']),
                esc(r['who'] or ''), esc(r['text'])) for r in rows)
    open_ = db.execute('SELECT count(*) FROM (%s)' % P.OPEN).fetchone()[0]
    right = ('<div class="col form noprint" id="write"><div class="t">%s</div><div class="card">%s<form method="post" '
             'action="/shift"><input type="hidden" name="do" value="note"><input type="hidden" name="at" value="%d">'
             '<label for="s-t">What was done, what is left, what to look out for</label><textarea id="s-t" name="text" '
             'rows="9" maxlength="%d" required>%s</textarea><label class="tick"><input type="checkbox" name="follow" '
             'value="1"%s>Something in it needs a follow-up: keep it on MONITOR until somebody closes it</label><button '
             'class="do all">SIGN AS %s AND SAVE</button><div class="mut tiny mid">The numbers beside it are saved with '
             'it, as they stand now. A saved note can\'t be changed: a second one can be added.</div></form></div>' % (
                 'ADD TO THE NOTE' if mine else 'SIGN THE SHIFT', '<div class="box">%s</div>' % esc(error)
                 if error and draft.get('do') != 'shifts' else '', a, P.MOST, esc(draft.get('text', '')),
                 ' checked' if draft.get('follow') else '', esc(who['name'].upper())))
    right += ('<div class="card"><a href="/log?k=open"><b>%s open</b></a> <span class="mut">on the whole floor</span>'
              '</div>' % P.count(open_, 'follow-up'))
    right += shifts_form(shifts, error if draft.get('do') == 'shifts' else '', draft)
    return P.page(cfg, 'SHIFT NOTE', who, '<div class="col grow">%s</div>%s</div>' % (left, right), now)


def so_far(st, f, runs):
    x, rows = R.short(f), ''
    for c in sorted(f['cells'], key=lambda c: (-c['sec'][DOWN], c['name'])):
        run = S.share(dict(zip(S.STATUSES, c['sec'])))
        worst = '%s <span class="mut">%s</span>' % (esc(c['faults'][0][3]), R.said(c['faults'][0][1])) if c[
            'faults'] else '<span class="mut">no fault</span>' if R.there(c['sec']) >= 60 else (
                '<span class="mut">not run</span>')
        rows += '<tr><td><b>%s</b>%s</td>%s<td class="f">%s</td></tr>' % (
            esc(c['name']), ' <span class="mut">%d</span>' % c['press'] if c['press'] else '', ''.join(
                '<td class="n">%s</td>' % x for x in (
                    format(c['good'], ','), '-' if run is None else '%d%%' % run, R.said(c['sec'][DOWN])
                    if c['sec'][DOWN] >= 60 else '-', c['stops'], c['calls'] or '-', '%s of %d' % (
                        '<b>%d</b>' % c['late'] if c['late'] else 0, c['due']) if c['due'] else '-')), worst)
    if not rows:
        return '<div class="card">%s</div>' % SILENT
    big = (('good parts', format(x['good'], ',')), ('run time', '-' if x['run'] is None else '%d%%' % x['run']),
           ('down', R.said(x['down'])), (P.count(2, 'call for help', 'calls for help')[2:], x['calls']),
           ('audits late', '%d of %d' % (x['late'], x['due'])))
    return ('<div class="card"><div class="t">%s</div><div class="big">%s</div><div class="scroll"><table class="vt sm">'
            '<tr><th>Machine</th><th class="n">Good</th><th class="n">Run time</th><th class="n">Down</th><th class="n">'
            'Stops</th><th class="n">Calls</th><th class="n">Audits late</th><th>What stopped it the most</th></tr>%s'
            '</table></div></div>' % ('THE SHIFT SO FAR' if runs else 'THE SHIFT', ''.join(
                '<div><b>%s</b>%s</div>' % (v, t) for t, v in big), rows))


def notes(st, db, shift):
    return db.execute("SELECT * FROM log WHERE kind='shift' AND shift=? ORDER BY at", (shift,)).fetchall()


def signed_note(db, r, who, now):
    """a shift's note as it was signed, who corrected it, and who has read it"""
    later = db.execute('SELECT * FROM log WHERE ref=? ORDER BY id', (r['id'],)).fetchall()
    out = ''.join('<div class="box">%s, %s %s: %s</div>' % (
        'Corrected' if x['kind'] == 'fix' else 'Closed', esc(x['who'] or ''), P.moment(x['at'], now), esc(x['text']))
        for x in later if x['kind'] in ('fix', 'done'))
    read = [x for x in later if x['kind'] == 'read']
    said = 'Read by ' + ', '.join('%s, %s' % (esc(x['who'] or ''), P.moment(x['at'], now)) for x in read) if read else (
        'Nobody has read it yet.')
    button = '' if who['name'] in [x['who'] for x in read] + [r['who']] else (
        '<form method="post" action="/shift"><input type="hidden" name="do" value="read"><input type="hidden" '
        'name="ref" value="%d"><button class="small">I HAVE READ IT</button></form>' % r['id'])
    text, _, figures = r['text'].partition('\n\nThe shift as it stood at signing: ')
    return ('<div class="card person"><div class="e1"><span class="ser">%s</span><b>%s</b><span class="mut">%s</span>%s'
            '</div><div class="e2">%s</div>%s%s<div class="e3 mut"><span>%s</span>%s</div></div>' % (
                P.number(r['id']), esc(r['who'] or ''), P.full(r['at']), pill('FOLLOW-UP OPEN', 'warn') if r['follow']
                and not any(x['kind'] == 'done' for x in later) else '', esc(text),
                '<div class="mut tiny">As it stood at signing: %s</div>' % esc(figures) if figures else '', out, said,
                button))


def shifts_form(shifts, error, draft):
    rows = [(draft.get('n%d' % i, ''), draft.get('s%d' % i, '')) for i in range(6)] if draft.get('do') == 'shifts' else (
        list(shifts) + [('', '')] * 6)
    n = max(3, len(shifts) + 1, max([i + 1 for i, x in enumerate(rows[:6]) if x[0] or x[1]] + [0]))
    line = ('<div class="sh"><input name="n%d" value="%s" maxlength="20" aria-label="Name of shift %d" placeholder="%s">'
            '<input type="time" name="s%d" value="%s" aria-label="Start of shift %d"></div>')
    return ('<details class="card"%s><summary>THE PLANT\'S SHIFTS</summary><div class="mut tiny">%s</div>%s<form '
            'method="post" action="/shift"><input type="hidden" name="do" value="shifts">%s<button class="do all">SAVE '
            'THE SHIFTS</button><div class="mut tiny">When each one starts; it ends when the next one starts. The first '
            'one starts the plant\'s day, and Monday\'s first one the week. Reports that are issued stay as they are.'
            '</div></form></details>' % (
                '' if shifts and not error else ' open', 'Set: ' + ', '.join('%s %s' % (esc(x), time_said(y))
                                                                              for x, y in shifts) if shifts else
                'None are set yet, so everything goes by the day, from midnight to midnight.',
                '<div class="box">%s</div>' % esc(error) if error else '', ''.join(line % (
                    i, esc(rows[i][0]), i + 1, ('1st shift', '2nd shift', '3rd shift', '', '', '')[i], i,
                    esc(rows[i][1]), i + 1) for i in range(min(6, n)))))


def time_said(text):                                      # '14:00' as 2:00 PM
    h, m = divmod(R.minute(text), 60)
    return '%d:%02d %s' % (h % 12 or 12, m, 'AM' if h < 12 else 'PM')
