"""What one machine's messages add up to. By Ethan Brady & Ryan Raikes, 23 Dec 2026.

Cell.take(message, at) is given every whole message of one machine in the order the PLC said them, with the time it was
said, and answers what changed: a list of tuples, first the kind of change. The server writes them down; the checks in
../plc hold the same Cell against the PLC's own bits. No database and no clock of its own in here.

  ('start',)               the program has just started: what was on is off
  ('program', n)           which program this is (its table)
  ('on', n) ('off', n)     an alarm came on; an alarm cleared
  ('state', bits)          running 1, Auto 2, Manual 4 (2 and 4 together: a Red Rabbit), inactive 8, a bypass on 16
  ('good', n) ('reject', n) parts, -1 a part taken back        ('tote', n, side) a full tote's count, side 0, 1 or 2
  ('version', 'v31.2') ('press', n) ('line', fields)

The wire goes one way and a message can be lost (the Wi-Fi out for hours, the laptop off). It heals itself: once a minute
the PLC says its state or, by turns, one alarm that is still on, going around them in order. An alarm this Cell still has
on that the PLC passed over twice has cleared without our hearing it.
"""
import p833_dash_wire as W

LOST = 2                                                  # passed over this often: it cleared and we did not hear it
OFF = 3                                                   # parts a PLC may have made without saying so around a start
AGAIN_S = 120                                             # a full tote said twice within this is one tote


class Cell:
    def __init__(self):
        self.program = self.version = self.press = self.state = None
        self.heard = None                                 # when it last said anything at all
        self.on = {}                                      # number: [since when, how often passed over]
        self.turn = None                                  # the alarm the once-a-minute message named last
        self.total = {}                                   # kind: (the total, when), and a third: before a start

    def take(self, m, at):
        self.heard = at
        k, n = m['kind'], m.get('n')
        if k == W.ON:
            return self._on(n, at)
        if k == W.CLEARED:
            if n == W.STARTED:
                gone = [('off', x) for x in sorted(self.on)]
                self.on, self.turn, self.state = {}, None, None
                self.total = {x: (t[0], at, 'before the start') for x, t in self.total.items()}
                return [('start',)] + gone
            if n == W.NOTHING:
                gone, self.on, self.turn = sorted(self.on), {}, None
                return [('off', x) for x in gone]
            return [('off', n)] if self.on.pop(n, None) else []
        if k in (W.GOOD, W.REJECTS):
            step = self._step(k, n, at)
            return [('good' if k == W.GOOD else 'reject', step)] if step else []
        if k in (W.TOTE, W.TOTE_RH):                      # a call for help cut the very end of it off: the board has the
            old, self.total[k] = self.total.get(k), (n, at)             # message, the PLC cannot know that and says it
            again = old and len(old) == 2 and old[0] == n and at - old[1] < AGAIN_S                       # once more
            return [] if again else [('tote', n, k - W.TOTE)]
        if k == W.VERSION:
            v = 'v%d.%d' % (n // 10, n % 10)
            new, self.version = v != self.version, v
            return [('version', v)] if new else []
        if k == W.PRESS:
            new, self.press = n != self.press, n
            return [('press', n)] if new else []
        return [('line', m)]

    def _on(self, n, at):
        if W.STATE <= n <= W.LAST_STATE:
            new, self.state = n - W.STATE != self.state, n - W.STATE
            return [('state', self.state)] if new else []
        if W.WHICH < n < W.STATE:
            new, self.program = n - W.WHICH != self.program, n - W.WHICH
            return [('program', self.program)] if new else []
        if not 1 <= n <= W.LAST_ALARM:
            return []                                     # nothing any program says; a later one may
        if n not in self.on:
            self.on[n] = [at, 0]
            return [('on', n)]
        self.on[n][1] = 0                                 # said again: its turn. The ones between the last turn and this
        last, self.turn = self.turn, n                    # one, going up and around, were passed over
        if last is None:
            return []
        gone = []
        for x in sorted(self.on):
            if x != n and (last < x < n if last < n else x > last or x < n):
                self.on[x][1] += 1
                if self.on[x][1] >= LOST:
                    del self.on[x]
                    gone.append(('off', x))
        return gone

    def _step(self, k, n, at):                            # totals go 0 to 999 and around
        old, self.total[k] = self.total.get(k), (n, at)
        if old is None:
            return 0                                      # the first ever: only where the count stands
        step = (n - old[0]) % 1000
        if len(old) > 2:                                  # the PLC keeps its totals while it is off; a download sets
            return step if step <= OFF + (at - old[1]) / 20 else 0                            # them to 0: a new count
        if step > 899:
            step -= 1000                                  # taken back: a part that was counted good and then rejected
        return step if step <= 10 + (at - old[1]) / 5 else 0            # no machine makes a part every five seconds


def modes(state):                                         # the state's bits as words
    s = state or 0
    both = s & W.AUTO and s & W.MANUAL
    return {'running': bool(s & W.RUNNING), 'auto': bool(s & W.AUTO), 'manual': bool(s & W.MANUAL and not both),
            'rabbit': bool(both), 'inactive': bool(s & W.INACTIVE), 'bypass': bool(s & W.BYPASS)}
