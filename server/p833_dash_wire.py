"""The dashboard's messages: digits off the wire into numbers, and a line of a PLC's audit log back into its own words.

By Ethan Brady & Ryan Raikes, 23 Dec 2026. The PLC sends its audit log by itself, in a shorthand: it builds every line
from a few numbers and a fixed list of words, so the wire carries the numbers and the laptop spells the words. The PLC's
own routine is the other end of this file.

A message is two-digit groups and a check group of two digits, as on a bank account number: the whole number leaves 1
when divided by 97. The first digit is its kind:
  1 on    2 cleared    3 good parts, a running total    4 rejects, the same    5 a full tote, its count (6 its RH side)
  7 the program's version x 10    9 the press number: all six digits long, the number three of them
  8 a line of the audit log, 24 digits
For kinds 1 and 2: 1 to 896 the alarm's number, 901 to 959 (kind 1) which program this is, 960 to 991 (kind 1) the
machine's state, 2 000 nothing is on, 2 999 the program has just started.

The wire is off between messages. A group is one on and one off: how long the wire is on is its first digit, how long it
is off after that its second. A short pulse closes the message, a second of rest follows.

No supervisor's code or name is ever a field here; a supervisor is the place on the machine's list, 1 to 20. Python's own
library only, 3.6 or newer.
"""

ON, CLEARED, GOOD, REJECTS, TOTE, TOTE_RH, VERSION, LINE, PRESS = 1, 2, 3, 4, 5, 6, 7, 8, 9
NOTHING, STARTED, LAST_ALARM, WHICH, STATE, LAST_STATE = 0, 999, 896, 900, 960, 991
RUNNING, AUTO, MANUAL, INACTIVE, BYPASS = 1, 2, 4, 8, 16
FIELDS = (('line', 3), ('day', 2), ('hour', 2), ('minute', 2), ('event', 2), ('who', 2), ('slot', 1), ('side', 1),
          ('a', 3), ('b', 3))
SHORT = 6
LINE_DIGITS = 1 + sum(n for _, n in FIELDS) + 2
CELL, SETTINGS, MAINT, OPERATOR = 21, 22, 23, 24          # who, after the list's 20 places
CLOCKED = (4, 5, 6, 7, 8, 10)                             # events whose two numbers are a deadline's hour and minute
EVENTS = (1,) + tuple(range(3, 30))
CALL = 28                                                 # the line about a call for help: Plasti-Page's, not sent
BASE, STEP, REST = 60, 80, 1000                           # ms: a digit 0, each one more, the rest after a message


def with_check(s):                                        # any one wrong digit shows, and any two neighbours swapped
    return s + '%02d' % (98 - int(s + '00') % 97)


def number(kind, n):
    return with_check('%d%03d' % (kind, n))


def line(f):
    s = '%d' % LINE + ''.join('%0*d' % (n, f[k]) for k, n in FIELDS)
    assert len(s) == LINE_DIGITS - 2, f
    return with_check(s)


def on_wire(d):                                           # how long a message takes, ms, its closing pulse with it
    return sum(BASE + STEP * int(c) for c in d) + BASE


def read(d):
    """a message's digits as text -> {'kind': ..., 'n': ...} or a log line's fields; None: not whole"""
    if len(d) < SHORT or len(d) % 2 or set(d) - set('0123456789'):
        return None
    if int(d) % 97 != 1 or not 2 <= int(d[-2:]) <= 98:
        return None
    kind = int(d[0])
    if kind == LINE:
        if len(d) != LINE_DIGITS:
            return None
        f, at = {'kind': LINE}, 1
        for k, n in FIELDS:
            f[k], at = int(d[at:at + n]), at + n
        sane = f['day'] <= 31 and f['hour'] < 24 and f['minute'] < 60 and f['event'] in EVENTS and f['who'] <= 24
        return f if sane else None
    return {'kind': kind, 'n': int(d[1:4])} if kind and len(d) == SHORT else None


def clock(h, m):
    return '%d:%02d %s' % (h % 12 or 12, m, 'AM' if h < 12 else 'PM')


def caught(a, w):                                         # what a Red Rabbit caught: each machine's own words
    if 'LogK_RRNums' in w:                                # Hush Panel: "clips 1 3"
        return w['LogK_RRClips'] + ''.join(w['LogK_RRNums'][2 * i:2 * i + 2] for i in range(6) if a >> i & 1)
    for one in ('LogK_RRCam', 'LogK_RRClips'):            # Camera Cover, Drain Plug: one thing to catch
        if one in w:
            return w[one]
    many = ('LogK_RRClip', 'LogK_RRTether') if 'LogK_RRClip' in w else (
        'LogK_RRBird', 'LogK_RRSeat', 'LogK_RRMetal', 'LogK_RRSeal')
    return ', '.join(w[t] for i, t in enumerate(many) if a >> i & 1)


def who(f, w, names, old=None):
    n = f['who']
    return {CELL: w['LogK_Cell'], SETTINGS: w['LogK_Settings'], OPERATOR: w['LogK_Operator'],
            MAINT: w.get('LogK_MaintKey') or w.get('LogK_Maint')}.get(n) or names.get(n) or (old or {}).get(n) or (
                'Supervisor %d' % n if n else '?')


def what(f, w, names, old=None):
    """what a line says, in the PLC's words. f: read()'s fields. w: the machine's own LogK_ words, out of its PLC file
    (../plc/make_tables.py). names: {place: name} from that line on; old: {place: name} before it, for the lines that
    tell of a place on the list (14 to 17).
    """
    e, a, b, s = f['event'], f['a'], f['b'], str(f['slot'])
    side = w[('LogK_LH', 'LogK_RH')[f['side'] - 1]] if f['side'] in (1, 2) and 'LogK_LH' in w else ''
    call = {2: 'Maint', 3: 'Tech', 4: 'Sup', 5: 'Qual', 6: 'Pack', 7: 'Aud', 8: 'Cam', 9: 'RR'}
    one = names.get(b) or 'Supervisor %d' % b
    was = (old or {}).get(b) or one
    if 4 <= e <= 7:
        text = w['LogK_Check'] + s + w['LogK_Paren'] + clock(a, b) + w['LogK_ParenEnd'] + w[
            ('LogK_Missed', 'LogK_NoParts', 'LogK_Notice', 'LogK_Skipped')[e - 4]]
    elif 21 <= e <= 25:
        text = w['LogK_RR'] + s + w[('LogK_RRPassed', 'LogK_RRNoMatch', 'LogK_RRNothing', 'LogK_RRSkip',
                                     'LogK_RRClear')[e - 21]]
    else:
        text = {1: lambda: w['LogK_CheckIn'] + (' ' + s if f['slot'] else '') + w['LogK_Counted'] + str(a),
                3: lambda: w['LogK_ToteNo'] + str(a),
                8: lambda: w['LogK_SkipOn1'] + clock(a, b) + w['LogK_SkipOn2'],
                9: lambda: w['LogK_SkipOff'],
                10: lambda: w['LogK_Deadline'] + s + w['LogK_SetTo2'] + clock(a, b),
                11: lambda: w['LogK_Deadline'] + s + w['LogK_Off'],
                12: lambda: w['LogK_Window'] + str(a // 60) + w['LogK_Hr'],
                13: lambda: w['LogK_NoticeSet'] + str(a) + w['LogK_Min'],
                14: lambda: w['LogK_Added'] + one,
                15: lambda: w['LogK_Renamed'] + was + w['LogK_To'] + one,
                16: lambda: w['LogK_NewCode'] + one,
                17: lambda: w['LogK_Removed'] + was,
                18: lambda: w['LogK_Started'],
                19: lambda: w['LogK_ToteSet'] + str(a) + w['LogK_Was'] + str(b) + w['LogK_ParenEnd'],
                20: lambda: w['LogK_RRCaught'] + caught(a, w),
                26: lambda: w['LogK_Deadline'] + s + w['LogK_RRDl'] + w['LogK_On' if a else 'LogK_Off'],
                27: lambda: w['LogK_RRSticker'] + w['LogK_On' if a else 'LogK_Off'],
                28: lambda: w['LogK_Call'] + w['LogK_Call' + call[a]] + w['LogK_PressP'] + str(b) + w['LogK_ParenEnd']
                if a in call else w['LogK_Call'] + str(a),
                29: lambda: w['LogK_PressSet'] + str(a) + w['LogK_Was'] + str(b) + w['LogK_ParenEnd']}[e]()
    if e in (1, 3):
        text += w['LogK_Plc'] + str(b) + (w['LogK_OK'] if a == b else w['LogK_SetTo'] + str(a))
    return side + text


def say(f, w, names, month, old=None):                    # the whole line, as the PLC keeps it
    return '%02d/%02d %s  %s  %s' % (month, f['day'], clock(f['hour'], f['minute']), who(f, w, names, old),
                                     what(f, w, names, old))
