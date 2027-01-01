/* Offline till: keeps the till usable without internet.
   - registers the service worker (see /sw.js) so the till page opens offline
   - when the connection is down, a checkout is saved on this device instead of failing
   - when it is back, the saved sales are sent one by one through the normal checkout, in order.
   Each sale carries its own one-time token, so a sale that was already received is never made twice. */
(function () {
  'use strict';
  var CFG = window.POS_CONFIG || {};
  var form = document.getElementById('checkoutForm');
  if (!form || !CFG.syncUrl) return;

  var KEY = 'posOfflineQueue:' + (CFG.businessId || '0');
  var T = function (s) { return typeof window.uiT === 'function' ? window.uiT(s) : s; };
  var syncing = false;

  function load() { try { var v = JSON.parse(localStorage.getItem(KEY) || '[]'); return Array.isArray(v) ? v : []; } catch (e) { return []; } }
  function save(q) { try { localStorage.setItem(KEY, JSON.stringify(q)); return true; } catch (e) { return false; } }
  function token() {
    if (window.crypto && crypto.randomUUID) return crypto.randomUUID().replace(/-/g, '');
    return (Date.now().toString(16) + Math.random().toString(16).slice(2) + Math.random().toString(16).slice(2)).slice(0, 32);
  }
  function csrf() {
    var el = document.querySelector('[name=csrfmiddlewaretoken]');
    if (el && el.value) return el.value;
    var m = document.cookie.match(/(?:^|; )csrftoken=([^;]+)/);
    return m ? decodeURIComponent(m[1]) : '';
  }

  // A page opened from the device's copy carries an old one-time token: every page load gets its own.
  var tokenInput = form.querySelector('[name=pos_token]');
  if (tokenInput) tokenInput.value = token();

  if ('serviceWorker' in navigator) {
    navigator.serviceWorker.register(CFG.workerUrl, { scope: '/' }).catch(function () {});
  }

  /* ---------- the little status bar ---------- */
  var bar = document.createElement('div');
  bar.id = 'offlineBar';
  bar.setAttribute('role', 'status');
  bar.hidden = true;
  bar.style.cssText = 'position:fixed;left:12px;bottom:12px;z-index:1090;max-width:min(92vw,420px);background:#111827;color:#fff;' +
    'padding:10px 14px;border-radius:12px;box-shadow:0 8px 24px rgba(0,0,0,.3);font-size:14px;line-height:1.4';
  document.body.appendChild(bar);

  function line(text, color) {
    var d = document.createElement('div');
    d.textContent = text;
    if (color) d.style.color = color;
    return d;
  }
  function button(label, fn) {
    var b = document.createElement('button');
    b.type = 'button';
    b.textContent = T(label);
    b.style.cssText = 'margin:6px 8px 0 0;padding:4px 10px;border-radius:8px;border:0;font-weight:600;cursor:pointer';
    b.addEventListener('click', fn);
    return b;
  }

  function render() {
    var q = load();
    var offline = !navigator.onLine;
    bar.replaceChildren();
    if (!offline && !q.length) { bar.hidden = true; return; }
    bar.hidden = false;
    if (offline) bar.appendChild(line(T('You are offline. Sales are saved on this device and sent when the internet is back.'), '#fcd34d'));
    if (q.length) {
      var waiting = q.filter(function (s) { return !s.problem; }).length;
      if (waiting) bar.appendChild(line(waiting + ' ' + T(waiting === 1 ? 'sale waiting to be sent' : 'sales waiting to be sent')));
      q.forEach(function (s, i) {
        if (!s.problem) return;
        var row = line(T('A saved sale was not accepted:') + ' ' + s.problem, '#fca5a5');
        row.appendChild(document.createElement('br'));
        row.appendChild(button('Try again', function () { delete q[i].problem; save(q); render(); sync(); }));
        row.appendChild(button('Discard', function () {
          if (!confirm(T('Discard this saved sale? It will not be recorded.'))) return;
          q.splice(i, 1); save(q); render();
        }));
        bar.appendChild(row);
      });
      if (!offline && waiting && !syncing) bar.appendChild(button('Send now', sync));
    }
  }

  /* ---------- saving a sale while offline ---------- */
  document.addEventListener('submit', function (e) {
    if (e.target !== form || navigator.onLine) return;
    e.preventDefault();
    e.stopImmediatePropagation();
    var payment = (form.querySelector('#id_payment_method') || {}).value;
    var rows = form.querySelectorAll('[name=product_id]');
    if (!payment || !rows.length) return;                    // the page's own checks explain what is missing
    var fields = [];
    new FormData(form).forEach(function (v, k) {
      if (k !== 'csrfmiddlewaretoken' && typeof v === 'string') fields.push([k, v]);
    });
    var sale = { token: token(), at: new Date().toISOString(), fields: fields };
    var q = load();
    q.push(sale);
    if (!save(q)) { alert(T('This device has no room to save the sale. Free some space and try again.')); return; }
    try { localStorage.removeItem('pos_cart'); } catch (err) {}
    render();
    alert(T('Saved on this device. It will be recorded and its receipt created when the internet is back.'));
    location.reload();
  }, true);

  /* ---------- sending saved sales ---------- */
  function send(sale) {
    var body = new URLSearchParams();
    sale.fields.forEach(function (p) { if (p[0] !== 'pos_token') body.append(p[0], p[1]); });
    body.set('pos_token', sale.token);
    body.set('offline_at', sale.at);
    return fetch(CFG.syncUrl, {
      method: 'POST', credentials: 'same-origin',
      headers: { 'X-CSRFToken': csrf(), 'X-Offline-Sync': '1', 'Accept': 'application/json', 'Content-Type': 'application/x-www-form-urlencoded' },
      body: body.toString()
    });
  }

  function sync() {
    if (syncing || !navigator.onLine) return;
    var q = load();
    if (!q.some(function (s) { return !s.problem; })) return;
    syncing = true;
    render();
    var sent = 0;
    (function next() {
      var q2 = load();
      var i = q2.findIndex(function (s) { return !s.problem; });
      if (i < 0) return done();
      send(q2[i]).then(function (res) {
        var type = res.headers.get('content-type') || '';
        if (res.status === 401 || res.status === 403 || type.indexOf('json') < 0) throw new Error('auth');
        return res.json();
      }).then(function (data) {
        var cur = load();
        var at = cur.findIndex(function (s) { return s.token === q2[i].token; });
        if (at < 0) return next();
        if (data.ok) { cur.splice(at, 1); sent++; }
        else cur[at].problem = (data.messages && data.messages[0]) || T('The sale could not be recorded.');
        save(cur);
        next();
      }).catch(function () { done(); });                      // offline again or signed out: keep everything, try later
    })();
    function done() {
      syncing = false;
      render();
      if (sent) {
        var n = document.createElement('div');
        n.textContent = sent + ' ' + T(sent === 1 ? 'saved sale was recorded.' : 'saved sales were recorded.');
        n.style.cssText = 'margin-top:6px;color:#86efac';
        bar.hidden = false;
        bar.appendChild(n);
        setTimeout(render, 6000);
      }
    }
  }

  window.addEventListener('online', function () { render(); sync(); });
  window.addEventListener('offline', render);
  setInterval(function () { if (navigator.onLine && load().length) sync(); }, 30000);
  render();
  sync();
})();
