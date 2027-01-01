/* "Install app" button: registers the service worker on every page (so the browser considers the site installable)
   and shows a button in the top bar when installing is possible.
   - Android / desktop Chrome and Edge: the button opens the browser's own install prompt.
   - iPhone / iPad (Safari has no install prompt): the button explains Share > Add to Home Screen.
   - Already installed (opened from the home screen icon): the button stays hidden. */
(function () {
  'use strict';
  var btn = document.getElementById('installAppBtn');
  var T = function (s) { return typeof window.uiT === 'function' ? window.uiT(s) : s; };

  if ('serviceWorker' in navigator && window.isSecureContext) {
    var url = btn && btn.getAttribute('data-worker');
    if (url) navigator.serviceWorker.register(url, { scope: '/' }).catch(function () {});
  }
  if (!btn) return;

  var standalone = (window.matchMedia && window.matchMedia('(display-mode: standalone)').matches) || window.navigator.standalone === true;
  if (standalone) return;

  var deferred = null;
  window.addEventListener('beforeinstallprompt', function (e) {
    e.preventDefault();
    deferred = e;
    btn.hidden = false;
  });
  window.addEventListener('appinstalled', function () { deferred = null; btn.hidden = true; });

  var ua = navigator.userAgent || '';
  var ios = /iphone|ipad|ipod/i.test(ua) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
  if (ios) btn.hidden = false;

  btn.addEventListener('click', function () {
    if (deferred) {
      deferred.prompt();
      deferred.userChoice.finally(function () { deferred = null; btn.hidden = true; });
    } else if (ios) {
      alert(T('To install: tap the Share button, then "Add to Home Screen".'));
    } else {
      alert(T('To install: open the browser menu and choose "Install app" or "Add to Home screen".'));
    }
  });
})();
