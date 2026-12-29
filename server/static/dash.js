// MONITOR keeps itself fresh and fits its screen. By Ethan Brady & Ryan Raikes, 23 Dec 2026.
// It never shows old numbers as new: no answer for 30 seconds and the page goes gray and says since when. It asks on, so
// it comes back by itself after a power cut or an update of the laptop. On the other pages it is only the PRINT button.
(function () {
  'use strict';
  document.addEventListener('click', function (e) {
    if (e.target.hasAttribute && e.target.hasAttribute('data-print')) print();
  });
  var body = document.body, live = document.getElementById('live');
  if (!live) return;
  var screen = document.querySelector('.screen'), clock = document.getElementById('clock'),
      shift = document.getElementById('shift');
  var EVERY = 5000, OLD = 30000, last = Date.now(), shown = live.innerHTML;

  function fit() {
    if (innerWidth <= 900) { screen.style.transform = ''; return; }
    var k = Math.min(innerWidth / 1920, innerHeight / 1080);
    screen.style.transform = 'translate(' + Math.max(0, (innerWidth - 1920 * k) / 2) + 'px,' +
      Math.max(0, (innerHeight - 1080 * k) / 2) + 'px) scale(' + k + ')';
  }

  function take(text, version) {
    if (version !== body.dataset.version) { location.reload(); return; }     // the program on the laptop is a new one
    last = Date.now();
    body.classList.remove('old');
    if (text !== shown) { live.innerHTML = shown = text; }
    var now = live.firstElementChild;
    clock.textContent = now.dataset.clock;
    shift.textContent = now.dataset.shift;
    body.classList.toggle('dim', now.dataset.dim === '1');
  }

  function ask() {
    var stop = window.AbortController ? new AbortController() : null;
    var limit = setTimeout(function () { if (stop) stop.abort(); }, 8000);
    fetch('/monitor/live', { cache: 'no-store', signal: stop ? stop.signal : undefined }).then(function (r) {
      if (!r.ok) throw new Error(r.status);
      return r.text().then(function (text) { take(text, r.headers.get('X-Dash-Version')); });
    }).catch(function () {
      if (Date.now() - last > OLD) {
        document.getElementById('since').textContent = new Date(last).toLocaleTimeString([], { hour: 'numeric',
          minute: '2-digit' });
        body.classList.add('old');
        body.classList.remove('dim');
      }
    }).then(function () { clearTimeout(limit); setTimeout(ask, EVERY); });
  }

  addEventListener('resize', fit);
  fit();
  setTimeout(ask, EVERY);
}());
