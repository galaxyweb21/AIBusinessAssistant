/* Idle sign-out helper: counts clicks, typing, touch, scrolling and voice as activity, keeps the server session alive while
   someone is working without loading pages (till, voice), warns two minutes before the sign-out, and signs out when it is time. */
(function () {
    'use strict';
    var body = document.body;
    var minutes = parseFloat(body && body.getAttribute('data-idle-minutes'));
    if (!minutes || minutes <= 0) return;

    var KEEPALIVE = body.getAttribute('data-keepalive-url');
    var LOGIN = body.getAttribute('data-login-url') || '/';
    var idleMs = minutes * 60000;
    var warnMs = Math.min(120000, idleMs / 2);
    var STORE = 'appLastActivity';
    var last = Date.now(), lastPing = Date.now(), lastStore = 0, dialog = null, countdown = null;

    function readShared() {
        try { var v = parseInt(localStorage.getItem(STORE), 10); return isNaN(v) ? 0 : v; } catch (e) { return 0; }
    }
    function touch() {
        last = Date.now();
        if (last - lastStore > 5000) { lastStore = last; try { localStorage.setItem(STORE, String(last)); } catch (e) { /* private mode */ } }
        if (dialog && dialog.classList.contains('is-open')) return;      // once the warning is up, only the button counts
    }
    ['mousemove', 'mousedown', 'keydown', 'touchstart', 'scroll', 'wheel', 'input'].forEach(function (ev) {
        window.addEventListener(ev, function () { if (!dialog || !dialog.classList.contains('is-open')) touch(); }, { passive: true, capture: true });
    });
    document.addEventListener('app:activity', touch);

    function signOut() { window.location.href = LOGIN + '?next=' + encodeURIComponent(location.pathname + location.search); }

    function ping(force) {
        if (!KEEPALIVE) return Promise.resolve();
        return fetch(KEEPALIVE, { credentials: 'same-origin', cache: 'no-store', headers: { 'Accept': 'application/json', 'X-Requested-With': 'XMLHttpRequest' } })
            .then(function (r) { lastPing = Date.now(); if (r.status === 401 || r.status === 403) signOut(); })
            .catch(function () { /* offline: try again next tick, the server decides when it is really too late */ });
    }

    function build() {
        dialog = document.createElement('div');
        dialog.className = 'session-guard'; dialog.id = 'sessionGuard';
        dialog.setAttribute('role', 'alertdialog'); dialog.setAttribute('aria-modal', 'true'); dialog.setAttribute('aria-labelledby', 'sessionGuardTitle');
        dialog.innerHTML = '<div class="session-guard__box"><h2 id="sessionGuardTitle">Still there?</h2>' +
            '<p>For your security you will be signed out in <strong id="sessionGuardTime">2:00</strong> because the app has been idle.</p>' +
            '<button type="button" class="session-guard__stay" id="sessionGuardStay">Stay signed in</button></div>';
        document.body.appendChild(dialog);
        countdown = dialog.querySelector('#sessionGuardTime');
        dialog.querySelector('#sessionGuardStay').addEventListener('click', function () {
            dialog.classList.remove('is-open'); touch(); ping(true);
        });
    }

    function fmt(ms) { var s = Math.max(0, Math.ceil(ms / 1000)); return Math.floor(s / 60) + ':' + ('0' + (s % 60)).slice(-2); }

    setInterval(function () {
        var shared = readShared();                                   // activity in another tab of the app counts too
        var latest = Math.max(last, shared), idle = Date.now() - latest;
        var open = dialog && dialog.classList.contains('is-open');
        if (open && shared > last) { dialog.classList.remove('is-open'); last = shared; return; }
        if (idle >= idleMs) { ping(true).then(signOut); signOut(); return; }
        if (idle >= idleMs - warnMs) {
            if (!dialog) build();
            if (!open) { dialog.classList.add('is-open'); var b = dialog.querySelector('#sessionGuardStay'); if (b) b.focus(); }
            countdown.textContent = fmt(idleMs - idle);
            return;
        }
        // working: let the server know now and then so it does not count a busy till as idle
        if (latest > lastPing && Date.now() - lastPing > Math.min(60000, idleMs / 4)) ping(false);
    }, 1000);
})();
