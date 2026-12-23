// The test panel: what the made-up floor does now, and the buttons to take a hand in it. By Ethan Brady & Ryan Raikes,
// 23 Dec 2026.
(function () {
  'use strict';
  var HANDS = [
    ['fault', [['fault', 'FAULT ON', 1], ['clear', 'CLEAR IT']],
      'The alarm comes on and the machine stops. MONITOR has it in 5 to 15 seconds, and again when it clears.'],
    ['', [['part', 'ONE GOOD PART'], ['reject', 'ONE REJECT'], ['tote', 'A FULL TOTE'],
      ['miscount', 'TOTE COUNT WAS OFF']],
      'Its tile and MACHINES count the part. The totes are in LOG, under Totes and labels.'],
    ['', [['late', 'AUDIT DEADLINE MISSED'], ['audit', 'SUPERVISOR DOES THE AUDIT'], ['rabbit', 'RED RABBIT PASSES'],
      ['badrabbit', 'RED RABBIT FAILS']],
      'AUDIT LATE until the supervisor does the audit. A Red Rabbit takes a minute; one that fails locks the machine ' +
      'until CLEAR IT.'],
    ['', [['wait', 'NOBODY AT IT'], ['manual', 'KEY IN MANUAL'], ['clear', 'RUN AGAIN']],
      'Nobody at it: WAITING after 3 minutes, INACTIVE after an hour. Go 1 HOUR AHEAD to see it.'],
    ['call', [['call', 'CALL FOR HELP', 1]],
      'It is on MONITOR under CALLS FOR HELP, as the paging program logs it.'],
    ['', [['unplug', 'UNPLUG THE MACHINE'], ['plcoff', 'ONLY ITS PLC OFF'], ['wifi', 'WI-FI OUT'],
      ['on', 'ALL BACK ON']],
      'NO SIGNAL after 3 minutes, INACTIVE after an hour: go 5 MINUTES or 1 HOUR AHEAD. With the Wi-Fi out the board ' +
      'keeps everything and sends it later, and LOG has the right times.'],
    ['press', [['press', 'MOVE IT TO THIS PRESS', 1], ['newplc', 'LOAD THE NEWEST PLC PROGRAM']],
      'VERSION INFO says which program is in each machine, LOG has both changes.']];
  var CALLS = [[2, 'Maintenance'], [3, 'Technician'], [4, 'Supervisor'], [5, 'Quality'], [6, 'Packaging']];
  var list = {}, chosen = '', rows = {}, busy = false, alive = true;

  function $(id) { return document.getElementById(id); }
  function make(tag, css, text) {
    var e = document.createElement(tag);
    if (css) e.className = css;
    if (text !== undefined) e.textContent = text;
    return e;
  }

  function options(select, some, pick) {
    select.textContent = '';
    some.forEach(function (x) {
      var o = make('option', '', x[1]);
      o.value = x[0];
      o.selected = x[0] === pick;
      select.appendChild(o);
    });
  }

  function press(what, n) {
    if (busy) return;
    busy = true;
    document.body.classList.add('busy');
    fetch('/do', { method: 'POST', headers: { 'X-Test-Panel': '1', 'Content-Type': 'application/json' },
      body: JSON.stringify({ do: what, n: n || 0, m: chosen }) }).then(function (r) { return r.json(); }).then(
      function (a) { say(a.said); }, function () { say('No answer: is its window still open?'); }).then(function () {
      busy = false;
      document.body.classList.remove('busy');
      look();
    });
  }

  function say(text) {
    $('said').hidden = !text;
    $('said').textContent = text || '';
  }

  function choose(key, scroll) {
    chosen = key;
    say('');
    $('name').textContent = list[key].name.toUpperCase();
    options($('f-fault'), list[key].alarms, list[key].often);
    document.querySelector('[data-do="reject"]').disabled = !list[key].rejects;
    if (scroll && innerWidth <= 1050) $('hand').scrollIntoView();
    look();
  }

  function build() {
    HANDS.forEach(function (h) {
      var box = make('div', 'hands'), line = make('div'), field = null;
      if (h[0] === 'press') {
        field = make('input', 'pn');
        field.type = 'number';
        field.min = 1;
        field.max = 999;
        field.setAttribute('aria-label', 'Press number');
      } else if (h[0]) {
        field = make('select');
        field.setAttribute('aria-label', h[0] === 'call' ? 'Who is called' : 'Which alarm');
      }
      if (field) {
        field.id = 'f-' + h[0];
        line.appendChild(field);
      }
      h[1].forEach(function (b) {
        var e = make('button', 'small' + (b[2] ? ' go' : ''), b[1]);
        e.dataset.do = b[0];
        e.addEventListener('click', function () {
          var n = b[2] ? parseInt(field.value, 10) || 0 : 0;
          if (b[0] === 'press' && (n < 1 || n > 999)) return say('Type a press number, 1 to 999.');
          press(b[0], n);
        });
        line.appendChild(e);
      });
      box.appendChild(line);
      box.appendChild(make('p', '', h[2]));
      $('groups').appendChild(box);
    });
    options($('f-call'), CALLS, 2);
  }

  function pill(m) {
    return make('span', 'pill s-' + (m.off ? 'no-signal' : m.status.toLowerCase().replace(' ', '-')), m.off || m.status);
  }

  function show(a) {
    $('clock').textContent = a.clock;
    $('ahead').textContent = a.ahead < 60 ? '' : 'The clock is ' + (a.ahead < 3600 ? '' :
      Math.floor(a.ahead / 3600) + ' h ') + Math.floor(a.ahead % 3600 / 60) + ' min ahead.';
    alive = a.alive;
    $('alive').textContent = alive ? 'HOLD THE FLOOR STILL' : 'LET IT LIVE BY ITSELF';
    $('aliveis').textContent = alive ? 'It lives by itself: faults come and go.' :
      'Held still: only you change something.';
    a.machines.forEach(function (m) {
      var e = rows[m.key];
      e.textContent = '';
      e.classList.toggle('on', m.key === chosen);
      e.appendChild(pill(m));
      e.appendChild(make('b', '', m.name));
      e.appendChild(make('span', 'mut', 'press ' + m.press));
      if (m.why && !m.off) e.appendChild(make('span', 'why', m.why));
      if (m.key === chosen) {
        $('is').textContent = '';
        $('is').appendChild(pill(m));
        $('is').appendChild(document.createTextNode(' ' + (m.off === 'WI-FI OUT' ? 'The machine is ' +
          m.status.toLowerCase() + '. Its board keeps ' + m.waiting + ' messages until the Wi-Fi is back.' :
          m.off ? '' : m.self ? m.why || 'It lives by itself.' : (m.why ? m.why + '. ' : '') + 'It stays so until you ' +
          'press something.')));
        if (document.activeElement !== $('f-press')) $('f-press').value = m.press;
      }
    });
    $('left').textContent = (a.left[2] < 15 ? '' : 'still to go: ' + [a.left[0] ? a.left[0] + ' names' : '', a.left[1] ?
      a.left[1] + (a.left[1] > 1 ? ' log lines' : ' log line') : ''].filter(Boolean).join(' and ') + ', about ' +
      (a.left[2] < 90 ? a.left[2] + ' s' : Math.round(a.left[2] / 60) + ' min') + '. ') + 'The newest is on top';
    $('wire').textContent = '';
    a.wire.forEach(function (w) {
      var r = make('tr');
      w.forEach(function (x) { r.appendChild(make('td', '', x)); });
      $('wire').appendChild(r);
    });
  }

  function look() {
    return fetch('/floor?m=' + encodeURIComponent(chosen), { cache: 'no-store' }).then(function (r) { return r.json(); })
      .then(show, function () { $('clock').textContent = 'STOPPED'; });
  }

  fetch('/list').then(function (r) { return r.json(); }).then(function (a) {
    document.querySelectorAll('#menu a').forEach(function (e) {
      e.href = location.protocol + '//' + location.hostname + ':' + a.dash + e.dataset.page;
      e.target = '_blank';
    });
    $('login').textContent = 'LOG asks for a name: type any, with the password ';
    $('login').appendChild(make('b', '', a.password));
    build();
    a.machines.forEach(function (m) {
      list[m.key] = m;
      rows[m.key] = make('button', 'm');
      rows[m.key].addEventListener('click', function () { choose(m.key, true); });
      $('list').appendChild(rows[m.key]);
    });
    document.querySelectorAll('.whole [data-do]').forEach(function (e) {
      e.addEventListener('click', function () { press(e.dataset.do, parseInt(e.dataset.n, 10) || 0); });
    });
    $('alive').addEventListener('click', function () { press('alive', alive ? 0 : 1); });
    choose(a.machines[0].key);
    setInterval(function () { if (!busy) look(); }, 1000);
  });
}());
