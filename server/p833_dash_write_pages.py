"""The pages one writes on: WRITE AN ENTRY, with the shift and its note in it, and the names on the machines' lists.
By Ethan Brady & Ryan Raikes, 28 Dec 2026.

One form for all that people write: maintenance, a turnover meeting, a shift's note, a tote label problem. Beside it is
the shift that is signed with it: its figures, its note, the note before, and what was written in it. Behind the sign-in:
people's names are on both pages. Python's own library only, 3.6 or newer.
"""
import re
from urllib.parse import urlencode

import p833_dash_pages as P
import p833_dash_report as R
import p833_dash_report_pages as RP
import p833_dash_store as S

esc, pill, DOWN, SILENT = P.esc, P.pill, RP.DOWN, RP.SILENT
KIND = (('maint', 'MAINTENANCE', 'What was done'),
        ('turnover', 'TURNOVER MEETING', 'What the next shift has to know'),
        ('shift', 'SHIFT NOTE', 'What was done, what is left, what to look out for'),
        ('label', 'TOTE LABEL PROBLEM', 'Or in your own words'))
NAME_MOST = 24                                            # letters of a name on a machine's list


# ------------------------------------------------------------------------------------------------------ WRITE AN ENTRY
def on_what(db, q, draft):                                # the entry it is written on: (which way, the entry), or Nones
    for k in ('fix', 'done', 'about'):
        n = draft.get(k) or q.get(k, '')
        if re.match(r'[0-9]{1,11}\Z', n):
            r = db.execute('SELECT * FROM log WHERE id=?', (int(n),)).fetchone()
            if r and (r['kind'] == 'fault' if k == 'about' else r['kind'] in P.NOTES):
                return k, r
    return None, None


def write_page(st, db, cfg, now, q, who, error='', draft=None):
    """the form, and beside it the shift. On a fault or on another entry there is only the form"""
    draft = draft or {}
    k, ref = on_what(db, q, draft)
    if ref:
        return P.page(cfg, 'WRITE AN ENTRY', who, on_entry(st, k, ref, now, who, error, draft), now)
    shifts, at = cfg['shifts'], draft.get('at') or q.get('at', '')
    t = float(at) if re.match(r'[0-9]{9,11}\Z', at) and float(at) <= now else now
    name, a, b, day = R.shift_at(shifts, t)
    mine = notes(db, R.label(name, day))
    left = form(st, cfg, q, who, '' if draft.get('do') == 'shifts' else error, draft, a,
                P.shift_said(R.label(name, day)), mine)
    right = the_shift(st, db, cfg, now, who, name, a, b, day, mine)
    set_ = shifts_form(shifts, error if draft.get('do') == 'shifts' else '', draft)
    return P.page(cfg, 'WRITE AN ENTRY', who, '<div class="col form">%s</div><div class="col grow">%s</div>' % (
        left, right + set_ if shifts else set_ + right), now)


def said_of(q):                                           # what was saved just now
    n = q.get('saved', '')
    if re.match(r'[0-9]{1,11}\Z', n):
        n = P.number(int(n))
        return ('<div class="box ok">Saved as %s. <a class="small" href="/log?q=%s&amp;k=all">SEE IT IN LOG</a></div>'
                % (n, n))
    return {'read': '<div class="box ok">Noted: you have read it.</div>', 'set': '<div class="box ok">The shifts are '
            'set.</div>'}.get(n, '')


def sign(who):
    return ('<button class="do all">SIGN AS %s AND SAVE</button><div class="mut tiny mid">A saved entry can\'t be '
            'changed. A correction is a new entry.</div>' % esc(who['name'].upper()))


def follow(draft):
    return ('<label class="tick"><input type="checkbox" name="follow" value="1"%s>It needs a follow-up: keep it on '
            'MONITOR until somebody closes it</label>' % (' checked' if draft.get('follow') else ''))


def form(st, cfg, q, who, error, draft, a, shift, mine):
    """one form for the four kinds. The kind that is picked shows what belongs to it (dash.css does that), so nothing
    that was typed is lost when somebody picks another"""
    kind = draft.get('kind') or q.get('k', '')
    kind = kind if kind in [x[0] for x in KIND] else 'shift' if q.get('at') else 'maint'
    machine = draft.get('machine', q.get('m', ''))
    picks = ''.join('<input type="radio" name="kind" id="k-%s" value="%s"%s><label for="k-%s">%s</label>' % (
        x, x, ' checked' if x == kind else '', x, t) for x, t, _ in KIND)
    words = ''.join('<span class="w-%s">%s</span>' % (x, t) for x, _, t in KIND)
    more = ('%s by %s is in already: yours is added to it. ' % (P.number(mine[-1]['id']), esc(mine[-1]['who'] or ''))
            if mine else '')
    taps = ''.join('<button class="small" name="label" value="%d" formnovalidate>%s</button>' % (
        i, t.replace('Tote label ', '').upper()) for i, t in enumerate(P.LABELS))
    return ('<div class="t">WRITE AN ENTRY</div>%s%s<div class="card"><form method="post" action="/write" class="wr">%s'
            '<input type="hidden" name="at" value="%d">'
            '<div class="w-maint w-turnover w-label"><label for="w-m">Machine</label><select id="w-m" name="machine" '
            'class="full">%s</select></div>'
            '<div class="w-shift box ok">It signs <b>%s</b>, with the figures beside it as they stand now. %s</div>'
            '<div class="w-label"><label>The tote label ... (one tap saves it)</label><div class="taps">%s</div></div>'
            '<div><label for="w-t">%s</label><textarea id="w-t" name="text" rows="8" maxlength="%d" required>%s'
            '</textarea>%s%s</div></form></div>' % (
                said_of(q), '<div class="box">%s</div>' % esc(error) if error else '', picks, a, P.options(
                    [('', 'The whole floor')] + [(k, P.name_of(st, k)) for k in P.machines(st, cfg)], machine),
                esc(shift), more, taps, words, P.MOST, esc(draft.get('text', '')), follow(draft), sign(who)))


def on_entry(st, k, ref, now, who, error, draft):         # a correction, a follow-up that is done, what was repaired
    what, note, label = {
        'fix': ('CORRECT AN ENTRY', 'The old entry stays as it is. This one points at it.', 'What is right'),
        'done': ('CLOSE A FOLLOW-UP', 'The entry stays; this one closes it.', 'What was done'),
        'about': ('WRITE WHAT WAS DONE', 'The month\'s report then says whether it helped.',
                  'What was repaired or changed')}[k]
    return ('<div class="col form on"><div class="t">%s<span class="tr">%s</span></div>%s<div class="card"><div '
            'class="mut">%s, %s</div><div '
            'class="pre"><b>%s</b></div><div class="mut tiny">%s</div><form method="post" action="/write"><input '
            'type="hidden" name="%s" value="%d"><label for="w-t">%s</label><textarea id="w-t" name="text" rows="8" '
            'maxlength="%d" required autofocus>%s</textarea>%s%s</form></div></div>' % (
                what, P.number(ref['id']), '<div class="box">%s</div>' % esc(error) if error else '',
                esc(P.name_of(st, ref['machine'])), P.moment(ref['at'], now), esc(ref['text']), note, k, ref['id'],
                label, P.MOST, esc(draft.get('text', '')), follow(draft) if k == 'about' else '', sign(who)))


# ------------------------------------------------------------------------------------------------- the shift beside it
def the_shift(st, db, cfg, now, who, name, a, b, day, mine):
    """what the machines say of it, its note, the note before, and what was written in it"""
    shifts, runs = cfg['shifts'], now < b
    before, said = R.shift_at(shifts, a - 1), P.shift_said(R.label(name, day))
    missing = R.unsigned(db, shifts, now)
    link = '<a class="small" href="/write?at=%d">%s</a>'
    out = '<div class="t">%s<span class="tr">%s to %s%s</span></div><div class="pick">%s%s</div>' % (
        esc(said.upper()), P.clock(a), P.clock(b), ', still running' if runs else '',
        link % (before[1], 'THE ONE BEFORE'), '' if runs else link % (b, 'THE ONE AFTER')
        + '<a class="small" href="/write?k=shift">THE ONE THAT RUNS NOW</a>')
    if missing and missing[2] and missing[1] != a:
        out += '<div class="box">The note of %s is not in yet. %s</div>' % (esc(P.shift_said(R.label(
            missing[0], R.shift_at(shifts, missing[1])[3]))), link % (missing[1], 'WRITE IT'))
    out += so_far(R.figures(st, db, shifts, a, b, now), runs)
    if mine:
        out += '<div class="t next">ITS NOTE</div>' + ''.join(signed_note(db, r, who, now, a) for r in mine)
    old = notes(db, R.label(before[0], before[3]))
    out += '<div class="t next">THE NOTE BEFORE<span class="tr">%s</span></div>' % esc(P.shift_said(R.label(
        before[0], before[3])))
    out += ''.join(signed_note(db, r, who, now, a) for r in old) or '<div class="card mut">Nobody signed one.</div>'
    rows = db.execute("SELECT * FROM log WHERE kind IN ('maint', 'turnover', 'label', 'done') AND at >= ? AND at < ? "
                      'ORDER BY at DESC, id DESC LIMIT 12', (a, b)).fetchall()
    if rows:
        out += '<div class="t next">WRITTEN IN THIS SHIFT</div><div class="card">%s</div>' % ''.join(
            '<div class="row"><div><b>%s</b> <span class="mut">%s, %s, %s</span><div class="pre">%s</div></div></div>'
            % (esc(P.name_of(st, r['machine'])), P.KINDS[r['kind']][0].capitalize(), P.clock(r['at']),
                esc(r['who'] or ''), esc(r['text'])) for r in rows)
    return out


def so_far(f, runs):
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
                    if c['sec'][DOWN] >= 60 else '-', c['stops'], '%s of %d' % (
                        '<b>%d</b>' % c['late'] if c['late'] else 0, c['due']) if c['due'] else '-')), worst)
    if not rows:
        return '<div class="card">%s</div>' % SILENT
    big = (('good parts', format(x['good'], ',')), ('run time', '-' if x['run'] is None else '%d%%' % x['run']),
           ('down', R.said(x['down'])), ('stop' if x['stops'] == 1 else 'stops', x['stops']),
           ('audits late', '%d of %d' % (x['late'], x['due'])))
    return ('<div class="card"><div class="t">%s</div><div class="big">%s</div><div class="scroll"><table class="vt sm">'
            '<tr><th>Machine</th><th class="n">Good</th><th class="n">Run time</th><th class="n">Down</th><th class="n">'
            'Stops</th><th class="n">Audits late</th><th>What stopped it the most</th></tr>%s'
            '</table></div></div>' % ('THE SHIFT SO FAR' if runs else 'THE SHIFT', ''.join(
                '<div><b>%s</b>%s</div>' % (v, t) for t, v in big), rows))


def notes(db, shift):
    return db.execute("SELECT * FROM log WHERE kind='shift' AND shift=? ORDER BY at", (shift,)).fetchall()


def signed_note(db, r, who, now, a):
    """a shift's note as it was signed, who corrected it, and who has read it. a: the shift that is on the page"""
    later = db.execute('SELECT * FROM log WHERE ref=? ORDER BY id', (r['id'],)).fetchall()
    out = ''.join('<div class="box">%s, %s %s: %s</div>' % (
        'Corrected' if x['kind'] == 'fix' else 'Closed', esc(x['who'] or ''), P.moment(x['at'], now), esc(x['text']))
        for x in later if x['kind'] in ('fix', 'done'))
    read = [x for x in later if x['kind'] == 'read']
    said = 'Read by ' + ', '.join('%s, %s' % (esc(x['who'] or ''), P.moment(x['at'], now)) for x in read) if read else (
        'Nobody has read it yet.')
    button = '' if who['name'] in [x['who'] for x in read] + [r['who']] else (
        '<form method="post" action="/write"><input type="hidden" name="do" value="read"><input type="hidden" '
        'name="at" value="%d"><input type="hidden" name="ref" value="%d"><button class="small">I HAVE READ IT</button>'
        '</form>' % (a, r['id']))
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
    return ('<details class="card set"%s><summary>THE PLANT\'S SHIFTS</summary><div class="mut tiny">%s</div>%s<form '
            'method="post" action="/write"><input type="hidden" name="do" value="shifts">%s<button class="do all">SAVE '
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


# ------------------------------------------------------------------------------------- the names on the machines' lists
def wrong_name(name):                                     # what is wrong with it, or nothing. (No code belongs in here)
    if len(name) > NAME_MOST or not name.isprintable():
        return 'A name has at most %d letters.' % NAME_MOST
    return 'Only the name: a code or a number never goes in here.' if len(re.findall(r'\d', name)) > 1 else ''


def seen(db, machine):                                    # {place: when it last did something}, from the PLC's own lines
    rows = db.execute("SELECT CAST(substr(wire, 13, 2) AS INTEGER) p, max(at) FROM log WHERE machine=? AND kind='line' "
                      'GROUP BY p', (machine,))
    return {p: at for p, at in rows if p and p <= S.PLACES}


def names_page(st, db, cfg, now, q, who, error='', draft=None):
    """who is on which place of a machine's list. The PLC only says the place; the names are typed here, once"""
    keys, draft = P.machines(st, cfg), draft or {}
    known = {k: {p: rows[-1][1] for p, rows in st.names(k, db).items()} for k in keys}
    used = {k: seen(db, k) for k in keys}
    open_ = {k: [p for p in sorted(used[k]) if not known[k].get(p)] for k in keys}
    key = draft.get('machine') or q.get('m', '')
    key = key if key in keys else next((k for k in keys if open_[k]), keys[0])
    other = q.get('from', '') if q.get('from', '') in keys and q.get('from') != key else ''
    body = ''
    for p in range(1, S.PLACES + 1):
        name = known[key].get(p, '')
        new = name or (known[other].get(p, '') if other else '')
        at = used[key].get(p)
        body += ('<div class="pl"><label for="p%d">%d</label><input id="p%d" name="p%d" value="%s" maxlength="%d" '
                 'autocomplete="off"%s><span class="mut">%s</span></div>' % (
                     p, p, p, p, esc(draft.get('p%d' % p, new)), NAME_MOST, ' class="new"' if new != name else '',
                     'last seen ' + P.moment(at, now) if at else ''))
    full = [k for k in keys if k != key and any(known[k].values())]
    fill = ('<form class="find" method="get" action="/names"><input type="hidden" name="m" value="%s"><select '
            'name="from" aria-label="Another machine">%s</select><button class="do">COPY ITS NAMES</button></form>' % (
                esc(key), P.options([(k, P.name_of(st, k)) for k in full], other)) if full else '')
    saved = '<div class="box ok">Saved: LOG and AUDITS have the names now.</div>' if q.get('saved') else ''
    top = ('<div class="t">THE NAMES ON %s\'S LIST</div>%s%s%s%s' % (
        esc(P.name_of(st, key).upper()), saved, '<div class="box">%s</div>' % esc(error) if error else '',
        '<div class="box">Filled in from %s, where a place had no name. Nothing is saved yet: look it over, then save.'
        '</div>' % esc(P.name_of(st, other)) if other else '', fill))
    left = ('<div class="col grow">%s<div class="card"><div class="mut">A machine only says "place 3 of my list". Type '
            'each name once, as the machine\'s own list has it. <b>Never a code.</b></div><form method="post" '
            'action="/names"><input type="hidden" name="machine" value="%s"><div class="pls">%s</div><button class="do '
            'all">SAVE THE NAMES</button></form></div></div>' % (top, esc(key), body))
    rows = ''.join('<a class="row%s" href="/names?%s"><b>%s</b>%s</a>' % (
        ' on' if k == key else '', esc(urlencode({'m': k})), esc(P.name_of(st, k)),
        pill('%d without a name' % len(open_[k]), 'warn') if open_[k] else
        '<span class="mut">%s</span>' % (P.count(sum(bool(x) for x in known[k].values()), 'name')
                                         if any(known[k].values()) else 'nobody seen yet')) for k in keys)
    right = ('<div class="col beside"><div class="t">THE MACHINES<span class="tr"><a class="small" href="/audits">BACK '
             'TO AUDITS</a></span></div><div class="card lines">%s</div></div>' % rows)
    return P.page(cfg, 'AUDITS', who, left + right, now)
