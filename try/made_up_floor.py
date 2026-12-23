"""A made-up floor to try the dashboard with: twelve machines, their PLCs and their boards, none of them real.

By Ethan Brady & Ryan Raikes, 23 Dec 2026. It is there to try the pages before any PLC is touched, and nothing in here
touches one. A made-up PLC says what a real one will say: the same digits, in the same order, no faster than the wire
lets it. A made-up board sends it on as a real board does: numbered, with its age, kept while the Wi-Fi is out.

start.py runs it beside the real server, and the test panel takes a hand in it. Nobody named in here exists, and no real
machine did any of this. Python's own library only, 3.6 or newer.
"""
import csv
import http.client
import json
import os
import random
import threading
import time
from collections import deque

import p833_dash_report as R
import p833_dash_store as S
import p833_dash_wire as W

NEVER = float('inf')
SUPERVISORS = {1: 'Supervisor A', 2: 'Supervisor B', 3: 'Supervisor C'}
HOURS = ((6, 1), (14, 2), (22, 3))                        # from which hour each is there
ON_TIME = {1: .95, 2: .7, 3: .85}                         # how often each comes before the deadline
DUE = ((1, 7), (2, 11), (3, 15), (4, 19), (5, 23), (6, 3))              # the audits' deadlines, slot and hour. Each has
#                                                           the four hours before it as its window, as in the PLC files
RABBITS = (1, 3, 5)                                       # the deadlines with a Red Rabbit after them
WHO = {2: 'Maintenance', 3: 'Technician', 4: 'Supervisor', 5: 'Quality', 6: 'Packaging', 7: 'Supervisor',
       8: 'Maintenance', 9: 'Maintenance'}                # whom a call for help is for, by its code
MORE = {7: ' for audit check-in', 8: ' for a camera fault', 9: ': the Red Rabbit failed'}
# key, its board, press, seconds a part, minutes between troubles, minutes a fault lasts, how far behind its version is
MACHINES = (('rsp_lh', 'RSP_LH', 14, 52, 150, 5, 0), ('rsp_rh', 'RSP_RH', 22, 52, 130, 6, 0),
            ('fsp_lh', 'FSP_LH', 26, 58, 120, 6, 1), ('fsp_rh', 'FSP_RH', 27, 58, 70, 11, 0),
            ('seatbelt', 'SEATBELT', 18, 47, 160, 5, 0), ('midgate', 'MIDGATE', 25, 66, 110, 7, 1),
            ('b_lower', 'B_LOWER', 31, 61, 85, 9, 0), ('hush', 'HUSH', 12, 44, 170, 4, 0),
            ('camcover', 'CAMCOVER', 9, 39, 190, 5, 0), ('drainplug', 'SPARE7', 33, 41, 200, 4, 0),
            ('a_pillar', 'A_PILLAR', 35, 55, 140, 7, 0), ('b_pillar', 'B_PILLAR', 29, 54, 145, 6, 0))
FIXED = ('Cleaned the sensor and set its gap. Ten parts, all good.', 'A loose plug at the valve block. Seated it.',
         'Reset it and ran it home. Nothing is bent.', 'New ribbon in the printer, cleaned the head.',
         'Air was low at the drop. The valve was half shut.', 'Took a broken clip out of the track.',
         'Wiped the lens. The light had moved, put it back.')
REPAIRED = ('Changed the switch, the old cable was cut.', 'New cylinder, the old one leaked past its seal.',
            'Shimmed the nest, the part sat 1 mm low.', 'New flow controls, set with the gauge.',
            'Moved the sensor 2 mm and locked it.', 'Taught the camera again with ten good parts.')
LATER = ('The camera bracket has play. Make a stiffer one.', 'Order a gripper pad, this one is worn.',
         'The guard\'s hinge is loose. Fix it on Saturday.', 'The printer needs a new head soon.')
TOLD = ('A good shift. %s was the one that cost time.', 'Two people short after lunch. %s waited for parts.',
        '%s was down in the morning, maintenance has it running again.', 'Nothing special. Keep an eye on %s.')
SIGNED = ('Ran the plan. %s gave the most trouble.', 'Maintenance was at %s twice. The rest ran.',
          'One new operator, stayed with them at %s.', 'Totes ran short for an hour. %s stood still for it.',
          'Good shift. Nothing left open but %s.', 'Swept the cells, labels refilled at %s.')
NOT_OFTEN = ('rabbit', 'audit', 'bypass', 'e-stop', 'estop', 'manual', 'rejected', 'memory', 'battery', 'box')
START, WHICH, ALARM, STATE, TOTE, VERSION, PRESS, MINUTE, GOOD, REJECTS, NAME, LINE = range(12)       # what a message is


def seconds(digits):                                      # how long it is on the wire: 100 ms and 100 ms x the digit,
    return sum(.2 + .1 * int(d) for d in digits)          # and 100 ms after each


class Machine:
    """one machine and its PLC, lived on in steps: live(until) says what went over its wire, [(when, digits)]"""

    def __init__(self, floor, key, press, cycle, trouble, fault, behind, t):
        self.floor, self.key, self.press, self.cycle = floor, key, press, cycle
        self.trouble_min, self.fault_min = trouble, fault
        self.table = table = floor.tables[key]
        self.r = random.Random(key)
        self.newest = int(round(float(table['plc'][1:]) * 10))
        self.version = self.newest - behind

        def of(kind, word):
            return [n for n, a in sorted(table['alarms'].items()) if a[0] == kind and word in a[1]]
        self.rabbit_due = of('audit', 'Rabbit')[0]
        self.late = next(n for n in of('audit', '') if n != self.rabbit_due)
        self.locked = of('down', 'Rabbit')[0]
        self.soon = next(iter(of('note', 'udit')))
        self.often = self.r.sample([n for n in of('down', '') + of('stop', '') if not any(w in table['alarms'][n][
            1].lower() for w in NOT_OFTEN)], 6)           # its usual troubles, the most often first
        self.t, self.line_no, self.kept = t, 0, deque(maxlen=50)
        self.good = self.reject = self.in_tote = 0
        self.tote_size = self.r.choice((24, 30, 36, 40))
        self.on, self.auto = set(), True
        self.moving = self.manual = self.rabbit = False
        self.at = dict.fromkeys(('pilot', 'part', 'tick', 'tail', 'idle', 'again', 'wire'), NEVER)
        self.pilot, self.audit, self.audit_was = None, None, 0
        self.cured = {}                                   # what a repair made of its usual troubles
        self.coarse = 0                                   # weeks gone by are told with fewer messages: so many seconds
        self.switch_on()

    # ------------------------------------------------------------------------------------------ the PLC and its wire
    def switch_on(self):
        """power: it has just started, which program it is, then all there is to say"""
        self.power, self.free, self.going, self.ticks = True, self.t, None, 0
        self.want, self.said, self.seen, self.turn, self.last = {START, WHICH, VERSION, PRESS}, set(), set(self.on), 0, 0
        self.state_said = self.good_said = self.reject_said = self.press_said = None
        self.totes, self.places, self.lines, self.tell = [], list(range(1, 21)), [], {GOOD, REJECTS}
        self.moving = self.running = self.inactive = False
        self.at.update(tick=self.t + 60, again=self.t + 28800, part=NEVER, tail=NEVER, idle=self.t + 3600, wire=self.t)

    def switch_off(self):
        self.power = self.moving = False

    def news(self, alarm=False):                          # there is something to say: now, or when the wire is free
        if self.at['wire'] == NEVER:
            self.at['wire'] = max(self.t, self.free)
        elif alarm and self.going and self.going[0] >= NAME:
            self.going, self.at['wire'] = None, self.t + 1                    # a long message steps aside for it

    def bits(self):
        return (W.RUNNING * (self.auto and self.running) + W.AUTO * self.auto
                + W.MANUAL * (self.manual or self.auto and self.rabbit) + W.INACTIVE * self.inactive)

    def pick(self):
        """the next message, the first of these that has one, in the order of the PLC's own routine"""
        want, few = self.want, self.coarse
        if START in want:
            return START, W.number(W.CLEARED, W.STARTED)
        if WHICH in want:
            return WHICH, W.number(W.ON, W.WHICH + self.table['id'])
        news = self.seen | (self.said - self.on)
        if news:
            n = min((x for x in news if x > self.last), default=min(news))
            return ALARM, W.number(W.ON if n in self.seen else W.CLEARED, n), n
        if self.bits() != self.state_said:
            return STATE, W.number(W.ON, W.STATE + self.bits())
        if self.totes:
            return TOTE, W.number(*self.totes[0])
        if VERSION in want:
            return VERSION, W.number(W.VERSION, self.version)
        if PRESS in want or self.press != self.press_said:
            return PRESS, W.number(W.PRESS, self.press)
        if MINUTE in want:
            if not self.turn:
                return MINUTE, W.number(W.ON, W.STATE + self.bits())
            n = min((x for x in self.said if x > self.last), default=min(self.said) if self.said else 0)
            return MINUTE, W.number(W.ON if n else W.CLEARED, n), n
        if self.good != self.good_said and (not few or GOOD in self.tell):
            return GOOD, W.number(W.GOOD, self.good)
        if self.reject != self.reject_said and self.table['counts_rejects'] and (not few or REJECTS in self.tell):
            return REJECTS, W.number(W.REJECTS, self.reject)
        if self.places:
            return NAME, W.name(self.places[0], SUPERVISORS.get(self.places[0], ''))
        if self.lines:
            return LINE, self.lines[0]
        return None

    def sent(self, src, digits, n=0):                     # it went out whole: that is remembered
        value = int(digits[1:4])
        self.want.discard(src)
        self.tell.discard(src)
        if src == ALARM and n in self.seen:
            self.seen.discard(n)
            self.said.add(n)
        elif src == ALARM:
            self.said.discard(n)
        elif src == STATE:
            self.state_said = value - W.STATE
        elif src == GOOD:
            self.good_said = value
        elif src == REJECTS:
            self.reject_said = value
        elif src == PRESS:
            self.press_said = value
        elif src == MINUTE:
            self.turn = 1 - self.turn
        elif src in (TOTE, NAME, LINE):
            del {TOTE: self.totes, NAME: self.places, LINE: self.lines}[src][0]
        self.last = n or self.last

    def _wire(self):
        if self.going:
            self.out.append((self.t, self.going[1]))
            self.sent(*self.going)
            self.going, self.free = None, self.t + 1
            self.at['wire'] = self.free
        else:
            self.going = self.pick()
            self.at['wire'] = self.t + seconds(self.going[1]) if self.going else NEVER

    def _tick(self):                                      # once a minute it says that it is here
        self.ticks += 1
        self.tell |= {GOOD, REJECTS}
        if not self.coarse or self.good == self.good_said or not self.ticks % 4:
            self.want.add(MINUTE)
        self.at['tick'] = self.t + (self.coarse or 60)
        self.news()

    def _again(self):                                     # every eight hours all of it once more
        if not self.coarse:
            self.want |= {WHICH, VERSION, PRESS}
            self.good_said = self.reject_said = None
            self.places, self.lines = list(range(1, 21)), list(self.kept)
            self.news()
        self.at['again'] = self.t + 28800

    # --------------------------------------------------------------------------------------------- what the machine does
    def go(self):
        if not self.moving:
            self.step()
            self.moving = True
            self.at.update(tail=NEVER, idle=NEVER, part=self.t + self.cycle)

    def halt(self):
        if self.moving:
            self.moving = False
            self.step()
            self.at['part'] = NEVER

    def step(self):                                       # its cycle moved just now: "running" for three minutes more
        self.running, self.inactive = self.auto, False
        self.at.update(tail=self.t + 180, idle=self.t + 3600)
        self.news()

    def _tail(self):
        self.running = False
        self.news()

    def _idle(self):                                      # an hour without a step, and not in Manual
        self.inactive = not self.manual
        self.news()

    def _part(self):
        self.one_part(self.r.random() < .012)
        self.at['part'] = self.t + self.cycle * self.r.uniform(.85, 1.3)

    def one_part(self, bad=False):
        if bad:
            self.reject = (self.reject + 1) % 1000
        else:
            self.good, self.in_tote = (self.good + 1) % 1000, self.in_tote + 1
            if self.in_tote >= self.tote_size:
                self.full_tote()
        if not self.moving:
            self.step()
        elif not self.coarse:
            self.news()

    def full_tote(self):
        r, n = self.r, max(1, self.in_tote)
        self.totes.append((r.choice((W.TOTE, W.TOTE_RH)) if self.table['sides'] else W.TOTE, n))
        self.in_tote = 0
        self.news()
        due, slot = self.upcoming()
        if self.coarse and slot not in RABBITS and r.random() < .006:         # the operator says No: the real count, and
            self.count(3, self.supervisor(self.t), 0, n)                      # it is the next deadline's audit too
            self.audit, self.audit_was = None, due
        if self.coarse and r.random() < .003:
            self.floor.note(self, 'label', None, SUPERVISORS[self.supervisor(self.t)])

    def alarm(self, n, on=True):
        if on and n not in self.on:
            self.on.add(n)
            self.seen.add(n)
            self.news(True)
        elif not on and n in self.on:
            self.on.discard(n)
            self.news(True)

    def line(self, event, who, slot=0, a=0, b=0, side=0):                     # a line of its audit log
        x, self.line_no = time.localtime(self.t), (self.line_no + 1) % 1000
        d = W.line(dict(line=self.line_no, day=x.tm_mday, hour=x.tm_hour, minute=x.tm_min, event=event, who=who,
                        slot=slot, side=side, a=a, b=b))
        self.kept.append(d)
        self.lines.append(d)
        self.news()

    def sides(self):                                      # a machine that makes LH and RH writes a line for each
        return (1, 2) if self.table['sides'] else (0,)

    def count(self, event, who, slot, most=0):            # a tote is counted: an audit, or the real count after a No
        for side in self.sides():
            n = self.r.randint(3, max(4, (most or self.tote_size) - 1))
            good = event == 1 and self.r.random() < .93
            self.line(event, who, slot, n, n if good else n + self.r.choice((-1, 1)), side)

    def call(self, code, who=W.OPERATOR):
        self.floor.call(self, code)
        self.line(28, who, 0, code, self.press)

    # ---------------------------------------------------------- the pilot: what it does if nobody takes a hand in it
    def fly(self, pilot, told=False):                     # a generator that yields the seconds until it goes on, or None
        self.pilot, self.told = pilot, told
        self.at['pilot'] = self.t if pilot else NEVER

    def _pilot(self):
        if not self.floor.alive and not self.told:        # the test panel holds the floor still
            self.at['pilot'] = self.t + 5
            return
        try:
            self.at['pilot'] = self.t + max(0, next(self.pilot))
        except StopIteration:
            self.fly(self.work())

    def work(self):
        trouble = self.t + self.quiet_for()
        if self.audit and self.audit[0] < self.t:         # its deadline went by while it was held still
            self.audit = None
        while True:
            due, slot, comes = self.audit = self.audit or self.next_audit()
            if not self.floor.people(self.t):
                self.halt()
                yield min(600, max(1, due - self.t))
                if self.t >= due:                         # a deadline with nobody there
                    self.line(5, W.CELL, slot, time.localtime(due).tm_hour)
                    self.audit = None
                continue
            if not self.floor.people(due - 7200):         # the first part came less than the notice before it
                yield from self.go_on(due - self.t)
                self.line(6, W.CELL, slot, time.localtime(due).tm_hour)
                self.audit = None
                continue
            self.go()
            yield min(trouble, comes, due, self.t + 900) - self.t
            if self.audit and self.t >= min(comes, due):
                yield from self.audited()
            elif due - 1800 <= self.t and not self.coarse:
                self.alarm(self.soon)
            if self.t >= trouble:
                yield from self.trouble()
                trouble = self.t + self.quiet_for()

    def go_on(self, long):
        self.go()
        yield long

    def quiet_for(self):                                  # (more goes on while somebody watches)
        return self.r.expovariate(1 / (60.0 * self.trouble_min / (1 if self.coarse else 3)))

    def trouble(self):
        r, what = self.r, self.r.random()
        if what < .62:                                    # a fault, its usual ones the most often
            n = self.often[min(int(r.expovariate(.9)), 5)]
            left = self.cured.get(n, 1)                   # (less often since it was repaired, or longer)
            if r.random() < left:
                yield from self.down_for(n, min(5400, max(25, 60 * self.fault_min * max(1, left)
                                                          * r.lognormvariate(-.35, .8))))
        elif what < .9:                                   # no parts, or nobody at it
            self.halt()
            yield r.uniform(150, 1500)
        else:
            yield from self.manual_for(r.uniform(90, 500))

    def down_for(self, n, long):
        r = self.r
        self.halt()
        self.alarm(n)
        if long > 200:
            yield 90
            if r.random() < .7:
                self.call(8 if 'camera' in self.table['alarms'][n][1].lower() else 2)
            yield long - 90
            if r.random() < .16:
                self.floor.note(self, 'maint', r.choice(FIXED), r.choice(('Tech A', 'Tech B')))
            elif r.random() < .035:                       # a repair, written on the fault itself: did it work?
                self.floor.note(self, 'maint', r.choice(REPAIRED), r.choice(('Tech A', 'Tech B')), fault=n)
                self.cured[n] = r.choice((.1, .15, .2, .9, 1, 1.8))
            elif r.random() < .04:
                self.floor.note(self, 'maint', r.choice(LATER), 'Tech A', True)
        else:
            yield long
        self.alarm(n, False)

    def manual_for(self, long):
        self.by_hand(True)
        yield long
        self.by_hand(False)

    def by_hand(self, on):                                # the key in Manual, or back in Auto
        self.halt()
        self.auto, self.manual = not on, on
        self.running = self.inactive = False
        self.at.update(tail=NEVER, idle=NEVER if on else self.t + 3600)
        self.news()

    # ---------------------------------------------------------------------------------- the audits and the Red Rabbits
    def upcoming(self, after=0):                          # the next deadline: (when, slot)
        y, m, d = time.localtime(self.t)[:3]
        return min((t, s) for t, s in ((time.mktime((y, m, d + x, h, 0, 0, 0, 0, -1)), s) for x in (0, 1, 2)
                                       for s, h in DUE) if t > max(self.t, after))

    def next_audit(self):
        """(when it is due, its slot, when the supervisor comes for it)"""
        due, slot = self.upcoming(self.audit_was)
        self.audit_was = due
        early = self.r.random() < ON_TIME[self.supervisor(due - 60)]
        return due, slot, due + 60 * (-self.r.uniform(4, 100) if early else 3 + self.r.expovariate(1 / 16.0))

    @staticmethod
    def supervisor(t):                                    # whose shift it is
        h = time.localtime(t).tm_hour
        return max((x for x in HOURS if x[0] <= h), default=HOURS[-1])[1]

    def deadline(self):                                   # the one that was last: (slot, hour)
        h = time.localtime(self.t).tm_hour
        return max((x for x in DUE if x[1] <= h), key=lambda x: x[1], default=max(DUE, key=lambda x: x[1]))

    def audited(self):
        due, slot, comes = self.audit
        hour, self.audit = time.localtime(due).tm_hour, None
        if comes < due and self.r.random() < .02:         # skipped at the panel: the PLC says so at the deadline
            self.line(8, W.SETTINGS, 0, hour)
            yield from self.go_on(due - self.t)
            self.line(7, W.CELL, slot, hour)
        elif comes > due:
            yield from self.late_for(slot, hour, comes - self.t)
        else:
            yield from self.checked()

    def late_for(self, slot, hour, long):
        self.missed(slot, hour)
        yield long
        yield from self.checked(slot)

    def missed(self, slot, hour):                         # the deadline is over: the cell holds before the next part
        self.halt()
        self.alarm(self.soon, False)
        self.alarm(self.late)
        self.line(4, W.CELL, slot, hour)

    def checked(self, missed=0, rabbit=None, by_panel=False, good=True):
        """the supervisor counts the tote. The PLC writes it as the next deadline's audit, which it is, and not as the
        missed one's; then comes the Red Rabbit, if the next deadline has one, or else the missed one"""
        who, (due, slot) = self.supervisor(self.t), self.upcoming()
        self.audit, self.audit_was = None, due
        self.count(1, who, slot)
        self.alarm(self.late, False)
        self.alarm(self.soon, False)
        mine = slot if slot in RABBITS or by_panel else missed if missed in RABBITS else 0
        if mine if rabbit is None else rabbit:
            yield from self.red_rabbit(who, mine or slot, good and (by_panel or self.r.random() > .03), by_panel)

    def red_rabbit(self, who, slot, good, by_panel=False):
        r = self.r
        self.halt()
        self.alarm(self.rabbit_due)
        yield 10 if by_panel else r.uniform(20, 90) if r.random() < .94 else r.uniform(1000, 3000)
        self.alarm(self.rabbit_due, False)
        if not by_panel and r.random() < .02:             # the key in Manual: it is skipped
            self.line(24, W.MAINT, slot)
            return
        self.rabbit = True
        self.step()
        yield 25 if by_panel else r.uniform(35, 70)
        match = not good and not by_panel and r.random() < .4                 # something was caught, but not its defect
        for side in self.sides() if good else self.sides()[:1]:
            if good or match:
                self.line(20, who, slot, 1, 0, side)
            self.line(21 if good else 22 if match else 23, who, slot, 0, 0, side)
        self.rabbit = False
        self.step()
        if not good:
            self.alarm(self.locked)
            self.call(9, W.CELL)
            yield NEVER if by_panel else r.uniform(200, 1500)                 # (from the panel: until CLEAR IT)
            self.unlock(slot)

    def unlock(self, slot):
        self.line(25, W.MAINT, slot)
        self.alarm(self.locked, False)

    # ------------------------------------------------------------------------------------------------------ time goes on
    def live(self, until):
        self.out = []
        while self.power:
            what = min(self.at, key=self.at.get)
            if self.at[what] > until:
                break
            self.t, self.at[what] = max(self.t, self.at[what]), NEVER
            getattr(self, '_' + what)()
        self.t = max(self.t, until)
        return self.out

    # ------------------------------------------------------------------------------------ a hand from the test panel
    def hold(self):                                       # from now on it does only what it is told
        self.fly(None)
        self.rabbit = False
        self.halt()
        self.news()

    def clear(self):                                      # everything is cleared, and it runs by itself again
        if self.locked in self.on:
            self.unlock(self.deadline()[0])
        for n in sorted(self.on):
            self.alarm(n, False)
        self.rabbit = False
        if self.manual:
            self.by_hand(False)
        self.go()
        self.fly(self.work())

    def truth(self):                                      # what it does, in a word, and why
        text = self.table['alarms']
        on = [n for n in sorted(self.on) if text[n][0] in ('down', 'stop')]
        if not self.power:
            return 'OFF', ''
        if on and not self.rabbit:
            return 'FAULT', '; '.join(text[n][1] for n in on)
        if self.rabbit:
            return 'RED RABBIT', ''
        if self.manual:
            return 'MANUAL', ''
        for n in (self.late, self.rabbit_due):
            if n in self.on:
                return 'AUDIT LATE', text[n][1]
        return 'RUNNING' if self.moving else 'INACTIVE' if self.inactive else 'WAITING', ''


class Board:
    """what is between a wire and the laptop: it numbers the messages, keeps up to 1,000, and sends each with its age"""
    MOST = 1000

    def __init__(self, name, seed, t):
        self.name, self.r, self.queue, self.power, self.wifi = name, random.Random(seed), deque(), True, True
        self.rssi, self.bad = -self.r.randint(46, 74), 0
        self.switch_on(t)

    def switch_on(self, t):                               # what was waiting is gone, and its numbers start again
        self.power, self.boot, self.seq, self.lost, self.up_since, self.posted = (
            True, '%08x' % self.r.getrandbits(32), 0, 0, t, 0)
        self.queue.clear()

    def put(self, said):
        for at, digits in said if self.power else ():
            self.seq += 1
            if len(self.queue) >= self.MOST and not self.wifi:
                self.queue.popleft()
                self.lost += 1
            self.queue.append((self.seq, 1, digits, at))

    def says(self, now):
        self.rssi = max(-82, min(-42, self.rssi + self.r.randint(-1, 1)))
        return dict(fw='1.2.0-d1', up=int(max(0, now - self.up_since)), rssi=self.rssi, waiting=len(self.queue),
                    lost=self.lost, bad=self.bad)

    def due(self, now):                                   # something waits, or a minute has gone by
        return self.power and self.wifi and (self.queue or abs(now - self.posted) >= 60)

    def post(self, port, key, now):
        """one post over the network, as a real board does it. False: no answer, so it keeps them and tries again"""
        part = list(self.queue)[:20]
        body = json.dumps(dict(self.says(now), board=self.name, boot=self.boot, msgs=[
            [n, pin, d, max(0, int((now - at) * 1000))] for n, pin, d, at in part]))
        c = http.client.HTTPConnection('127.0.0.1', port, timeout=10)
        try:
            c.request('POST', '/data', body, {'X-P833-Key': key, 'Content-Type': 'application/json'})
            ok = c.getresponse().status == 200
        except (OSError, http.client.HTTPException):
            ok = False
        finally:
            c.close()
        for _ in part if ok else ():
            self.queue.popleft()
        self.posted = now if ok else self.posted
        return ok


class Floor:
    """all of them, and the time they live in. history() makes up the weeks before, run() is now, jump() goes ahead"""
    STEP = 6 * 3600

    def __init__(self, store, clock, port, key, calls_file, labels, cfg):
        self.store, self.clock, self.port, self.key, self.calls_file, self.labels, self.cfg = (
            store, clock, port, key, calls_file, labels, cfg)
        self.tables, self.lock, self.alive, self.bulk = store.tables, threading.RLock(), True, False
        self.r, self.open_from, self.at = random.Random(833), NEVER, 0
        self.rows, self.notes, self.open_notes, self.signed = [], [], [], 0
        self.machines, self.boards = {}, {}
        self.heard = {m[0]: deque(maxlen=40) for m in MACHINES}

    def people(self, t):
        """are they there? Three shifts, Monday 6 AM to Saturday 2 PM; and always while somebody watches"""
        x = time.localtime(t)
        return t >= self.open_from or 6 <= 24 * x.tm_wday + x.tm_hour < 5 * 24 + 14

    # --------------------------------------------------------------------------------------------- the weeks gone by
    def history(self, now, days, tell=lambda part: None):
        """up to now from the last thing the database heard, or from so many days ago"""
        streams = {s.board: s.cell for s in self.store.streams.values()}
        last = max([c.heard or 0 for c in streams.values()] + [0])
        start = max(last + 5, now - days * 86400)
        self.open_from = now - 9 * 3600
        for i, (key, board, *how) in enumerate(MACHINES):
            m, c = Machine(self, key, *(how + [start + i])), streams.get(board)
            if c:                                         # it goes on where it was
                m.press, m.version = c.press or m.press, int(round(float((c.version or 'v0')[1:]) * 10)) or m.version
                m.good, m.reject = c.total.get(W.GOOD, (0,))[0], c.total.get(W.REJECTS, (0,))[0]
                row = self.store.db.execute("SELECT wire FROM log WHERE machine=? AND kind='line' ORDER BY id DESC "
                                            'LIMIT 1', (key,)).fetchone()
                m.line_no = int(row['wire'][1:4]) if row else 0
                m.want, m.places, m.said = set(), [], set(c.on)                 # (no power-up: it never went off)
                m.good_said, m.reject_said, m.press_said = m.good, m.reject, c.press
            m.r.seed('%s %d' % (key, start))
            m.fly(m.work())
            self.machines[key], self.boards[key] = m, Board(board, '%s %d' % (board, start), start)
        self.signed = start
        if last:
            self._on_to(now, tell)
        else:
            was, S.QUIET_S = S.QUIET_S, 1500              # weeks gone by: a word every ten minutes will do, so the store
            try:                                          # must not take that for a machine that is silent
                self._on_to(now - 4 * 3600, tell, 600)
                self._on_to(now - 3 * 3600)
            finally:
                S.QUIET_S = was
        for i, m in enumerate(self.machines.values()):    # (each says all of it once more at an hour of its own)
            m.at['again'] = now + 3600 * (2 + i / 2.0)
        if not last:
            self._scene(now)

    def _scene(self, now):
        """how the floor stands when one opens MONITOR the first time: one of each"""
        m = self.machines
        for ago, key, act in ((3 * 3600, 'a_pillar', None), (5400, 'camcover', lambda x: x.hold()),
                              (1500, 'drainplug', None), (1200, 'b_lower', lambda x: x.fly(x.manual_for(3000))),
                              (780, 'midgate', lambda x: x.fly(x.late_for(*(x.deadline() + (2400,))))),
                              (500, 'fsp_rh', lambda x: x.fly(x.down_for(x.often[0], 1400)))):
            self._on_to(now - ago)
            if act:
                m[key].clear()
                m[key].hold()
                act(m[key])
            else:
                m[key].switch_off()
                self.boards[key].power = False
        self._on_to(now)

    def _on_to(self, until, tell=lambda part: None, coarse=150):
        """many hours at once: straight into the store, as it would have come in over them"""
        self.bulk = True
        first = at = min(m.t for m in self.machines.values())
        for m in self.machines.values():
            m.coarse = coarse if until - first > 600 else 0
        while at < until:
            at = min(at + self.STEP, until)
            for key, m in self.machines.items():
                b = self.boards[key]
                b.put(self._listen(key, m.live(at)))
                if b.power and b.wifi:
                    self.store.take(b.name, b.boot, [(n, pin, d, int((at - t) * 1000)) for n, pin, d, t in b.queue],
                                    b.says(at), '127.0.0.1', now=at)
                    b.queue.clear()
                    b.posted = at
            self._people_write(at)
            tell((at - first) / max(1.0, until - first))
        for m in self.machines.values():
            m.coarse = 0
            m.news()
        self.bulk, self.at = False, until

    def _people_write(self, at):
        x = time.localtime(at)
        if at < self.open_from and x.tm_wday < 5 and x.tm_hour >= 12 and self.r.random() < .6:            # a turnover
            worst = self.r.choice(('fsp_rh', 'fsp_rh', 'b_lower', 'midgate', 'rsp_rh'))
            self.notes.append((at - 60, 'turnover', self.r.choice(TOLD) % self.tables[worst]['name'],
                               SUPERVISORS[self.r.randint(1, 3)], None, False, 0))
        self._sign(at)
        for t, kind, text, who, machine, later, fault in sorted(self.notes, key=lambda n: n[0]):
            n = self.store.write(kind, text, who, machine, self._entry(machine, fault, t), later, at=t)
            if later:
                self.open_notes.append((n, machine, t))
        for n, machine, t in list(self.open_notes):       # most of what had to be done later was done
            if at - t > 4 * 86400 and self.r.random() < .15:
                self.store.write('done', 'Done, and tried with ten parts.', 'Tech B', machine, n, at=at - 30)
                self.open_notes.remove((n, machine, t))
        if self.rows:
            self.store.calls(sorted(self.rows), self.store.meta('calls') or {})
        self.notes, self.rows = [], []

    def _entry(self, machine, fault, t):                  # the entry of that fault: the last one before the note
        if not fault:
            return None
        with self.store.lock:
            r = self.store.db.execute("SELECT id FROM log WHERE machine=? AND n=? AND kind='fault' AND at<=? "
                                      'ORDER BY at DESC LIMIT 1', (machine, fault, t)).fetchone()
        return r['id'] if r else None

    def _sign(self, at):
        """the shifts that are over are signed by who was there, most of them, and read by who came after"""
        shifts = self.cfg['shifts']
        while shifts:
            name, a, b, day = R.shift_at(shifts, self.signed)
            if b + 1800 > min(at, self.open_from):        # (while somebody watches they can do it themselves)
                break
            self.signed = b
            if self.people(a) and self.people(b - 1) and self.r.random() < .9:
                worst = self.r.choice(('fsp_rh', 'fsp_rh', 'b_lower', 'midgate', 'rsp_rh'))
                text = self.r.choice(SIGNED) % self.tables[worst]['name']
                t, said = b - 60 * self.r.uniform(3, 20), R.label(name, day)
                with self.store.lock:
                    text += '\n\n' + R.signed(R.figures(self.store, self.store.db, shifts, a, b, t))
                n = self.store.write('shift', text, SUPERVISORS[Machine.supervisor(t)], None, None, False, said, at=t)
                if self.r.random() < .85:
                    t = b + 60 * self.r.uniform(2, 25)
                    self.store.write('read', 'Read.', SUPERVISORS[Machine.supervisor(t)], None, n, False, said, at=t)

    # ------------------------------------------------------------------------------------------------------------- now
    def run(self, stop):
        while not stop.wait(.4):
            with self.lock:
                now = self.clock.time()
                if now - self.at > 600:                   # this PC was asleep
                    self._on_to(now)
                self.at = now
                for key, m in self.machines.items():
                    b = self.boards[key]
                    b.put(self._listen(key, m.live(now)))
                    while b.due(now) and b.post(self.port, self.key, now):
                        pass

    def jump(self, s):
        """the hours to come, lived at once. The clock moves last, so no page sees a gap"""
        with self.lock:
            self._on_to(self.clock.time() + s)
            self.clock.ahead += s

    def _listen(self, key, said):
        self.heard[key].extend(said)
        return said

    def call(self, m, code):                              # what the paging program does with a call: a line in its log
        text = '%s requested to press %d%s.' % (WHO[code], m.press, MORE.get(code, ''))
        if self.bulk:
            self.rows.append((m.t, self.boards[m.key].name, m.press, WHO[code], text))
            return
        new = not os.path.exists(self.calls_file)
        with open(self.calls_file, 'a', encoding='utf-8', newline='') as f:
            w = csv.writer(f)
            if new:
                w.writerow('time board cell press code who message result attempts detail'.split())
            w.writerow((time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(m.t)), self.boards[m.key].name,
                        m.table['name'], m.press, code, WHO[code], text, 'paged', 1, ''))

    def note(self, m, kind, text, who, later=False, fault=0):
        text = text or self.r.choice(self.labels)
        if self.bulk:
            self.notes.append((m.t, kind, text, who, m.key, later, fault))
        else:
            self.store.write(kind, text, who, m.key, self._entry(m.key, fault, m.t), later)

    # ------------------------------------------------------------------------------------------------- the test panel's
    def do(self, key, what, n=0):
        """a button of the test panel. What it says back; a KeyError or a ValueError: there is no such thing"""
        with self.lock:
            now = self.clock.time()
            m, b = self.machines[key], self.boards[key]
            b.put(self._listen(key, m.live(now)))
            if not m.power and what not in ('on', 'press', 'unplug', 'plcoff', 'wifi'):
                return 'It is switched off. Press ALL BACK ON first.'
            return getattr(self, 'do_' + what)(m, b, now, n) or ''

    def do_fault(self, m, b, now, n):
        if m.table['alarms'][n][0] not in ('down', 'stop'):
            raise ValueError(n)
        m.hold()
        m.alarm(n)

    def do_clear(self, m, b, now, n):
        m.clear()

    def do_wait(self, m, b, now, n):
        m.hold()

    def do_manual(self, m, b, now, n):
        m.hold()
        m.by_hand(True)

    def do_part(self, m, b, now, n):
        m.one_part()

    def do_reject(self, m, b, now, n):
        if not m.table['counts_rejects']:
            return 'This machine does not count rejects.'
        m.one_part(True)

    def do_tote(self, m, b, now, n):
        m.in_tote = m.tote_size
        m.full_tote()

    def do_miscount(self, m, b, now, n):
        m.count(3, m.supervisor(now), 0)

    def do_late(self, m, b, now, n):
        m.hold()
        m.missed(*m.deadline())

    def do_audit(self, m, b, now, n):
        for _ in m.checked(rabbit=False):
            pass
        if not m.on:
            m.go()
            m.fly(m.work())

    def do_rabbit(self, m, b, now, n):
        if m.on:
            return 'Something is on. Press CLEAR IT first.'
        m.hold()
        m.fly(m.checked(rabbit=True, by_panel=True), told=True)

    def do_badrabbit(self, m, b, now, n):
        if m.on:
            return 'Something is on. Press CLEAR IT first.'
        m.hold()
        m.fly(m.checked(rabbit=True, by_panel=True, good=False), told=True)

    def do_call(self, m, b, now, n):
        if n not in range(2, 7):
            raise ValueError(n)
        m.call(n)
        b.bad += 1                                        # (it cuts a message of the data short, as a real one does)

    def do_press(self, m, b, now, n):
        if not 1 <= n <= 999:
            raise ValueError(n)
        m.press = n
        if m.power:
            m.news()

    def do_newplc(self, m, b, now, n):                    # a download: its totals begin at 0
        m.version, m.good, m.reject = m.newest, 0, 0
        m.switch_on()
        m.clear()

    def do_unplug(self, m, b, now, n):
        m.switch_off()
        b.power = False

    def do_plcoff(self, m, b, now, n):
        m.switch_off()

    def do_wifi(self, m, b, now, n):
        b.wifi = False

    def do_on(self, m, b, now, n):
        b.wifi = True
        if not b.power:
            b.switch_on(now)
        if not m.power:
            m.switch_on()
            m.clear()

    def everybody(self, back):                            # goes home, or comes back to work
        with self.lock:
            for key, m in self.machines.items():
                b = self.boards[key]
                b.put(self._listen(key, m.live(self.clock.time())))
                if m.power:
                    m.clear()
                    if not back:
                        m.hold()

    # ------------------------------------------------------------------------------------- what the test panel shows
    def state(self):
        with self.lock:
            out = []
            for key, m in self.machines.items():
                b, (status, why) = self.boards[key], m.truth()
                off = ('UNPLUGGED' if not b.power else 'PLC OFF' if not m.power else 'WI-FI OUT' if not b.wifi else '')
                out.append(dict(key=key, name=m.table['name'], press=m.press, status=status, why=why, off=off,
                                waiting=len(b.queue), self=m.pilot is not None and self.alive, good=m.good,
                                reject=m.reject))
            return out

    def left(self, key):
        """what still waits for its wire: (names, log lines, about how many seconds that takes)"""
        with self.lock:
            m = self.machines[key]
            if not m.power:
                return 0, 0, 0
            long = [seconds(W.name(n, SUPERVISORS.get(n, ''))) for n in m.places] + [seconds(d) for d in m.lines]
            return len(m.places), len(m.lines), int(sum(long) + len(long))

    def words(self, key):
        """what went over a wire last, the newest first: [(clock, digits, what it says)]"""
        with self.lock:
            m, out = self.machines[key], []
            for at, d in reversed(self.heard[key]):
                x, f = time.localtime(at), W.read(d)
                parts, i = [1] + {W.LINE: [n for _, n in W.FIELDS], W.NAME: [3] + [2] * (len(d) // 2 - 3)}.get(
                    f['kind'], [3]) + [2], 0
                shown = []                                # the digits by their meaning: 1 023 74
                for n in parts:
                    shown.append(d[i:i + n])
                    i += n
                out.append(('%s:%02d' % (W.clock(x.tm_hour, x.tm_min)[:-3], x.tm_sec), ' '.join(shown), self._say(m, f)))
            return out[:16]

    @staticmethod
    def _say(m, f):
        k, n = f['kind'], f.get('n')
        if k == W.LINE:
            return 'Log line %d: %s  %s' % (f['line'], W.who(f, m.table['words'], SUPERVISORS),
                                            W.what(f, m.table['words'], SUPERVISORS))
        if k == W.NAME:
            return 'Supervisors\' list, place %d: %s' % (f['place'], f['name'] or 'nobody')
        if k == W.ON and W.WHICH < n < W.STATE:
            return 'I am program %d: %s' % (n - W.WHICH, m.table['name'])
        if k == W.ON and W.STATE <= n <= W.LAST_STATE:
            bits = [w for b, w in ((1, 'running'), (2, 'Auto'), (4, 'Manual'), (8, 'inactive'), (16, 'a bypass is on'))
                    if n - W.STATE & b]
            return 'State: ' + (', '.join(bits) or 'nothing')
        if k in (W.ON, W.CLEARED) and 0 < n <= W.LAST_ALARM:
            return '%s: %s' % ('On' if k == W.ON else 'Cleared', m.table['alarms'][n][1])
        return {W.CLEARED: 'The program has just started' if n else 'Nothing is on', W.GOOD: 'Good parts, total %d' % n,
                W.REJECTS: 'Rejects, total %d' % n, W.TOTE: 'A full tote: %d' % n, W.TOTE_RH: 'A full tote, RH: %d' % n,
                W.VERSION: 'PLC program v%.1f' % (n / 10.0), W.PRESS: 'Press %d' % n}[k]
