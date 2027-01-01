/*
 * Delegated UI actions - replaces inline onclick/onchange/onsubmit/onkeyup so
 * the Content-Security-Policy can drop 'unsafe-inline' for script attributes.
 *
 * Markup (all optional, combine freely):
 *   data-action="fn"            click  -> window.fn(...args)       data-args='["a",1]'
 *   data-action-pass-el         pass the element as first argument (value "last": as last)
 *   data-change-action="fn"     change -> window.fn(element)
 *   data-keyup-action="fn"      keyup  -> window.fn(event)
 *   data-submit-on-change       change -> element.form.submit()
 *   data-print                  click  -> window.print()
 *   data-href="/url"            click  -> navigate (row links)
 *   data-stop-click             click does not reach ancestors' data-action/data-href
 *   data-remove-closest=".sel"  click  -> remove nearest ancestor matching selector
 *   <form data-confirm="msg">   submit -> cancelled unless confirm(msg)
 */
(function () {
    'use strict';

    function call(name, args) {
        var fn = window[name];
        if (typeof fn !== 'function') {
            if (window.console) console.warn('[actions] unknown function:', name);
            return;
        }
        return fn.apply(window, args);
    }

    function parseArgs(el) {
        var raw = el.getAttribute('data-args');
        if (!raw) return [];
        try {
            var parsed = JSON.parse(raw);
            return Array.isArray(parsed) ? parsed : [parsed];
        } catch (e) {
            return [];
        }
    }

    document.addEventListener('click', function (event) {
        // Walk up like native bubbling so data-stop-click behaves like stopPropagation().
        for (var el = event.target; el && el.nodeType === 1; el = el.parentElement) {
            var handled = false;
            if (el.hasAttribute('data-action')) {
                var args = parseArgs(el);
                if (el.hasAttribute('data-action-pass-el')) {
                    if (el.getAttribute('data-action-pass-el') === 'last') args.push(el); else args.unshift(el);
                }
                call(el.getAttribute('data-action'), args);
                handled = true;
            }
            if (el.hasAttribute('data-print')) { window.print(); handled = true; }
            if (el.hasAttribute('data-remove-closest')) {
                var target = el.closest(el.getAttribute('data-remove-closest'));
                if (target) target.remove();
                handled = true;
            }
            if (el.hasAttribute('data-href')) {
                window.location = el.getAttribute('data-href');
                return;
            }
            if (el.hasAttribute('data-stop-click')) return;
            if (handled && el.hasAttribute('data-action-once')) return;
        }
    });

    document.addEventListener('change', function (event) {
        var el = event.target;
        if (!el || el.nodeType !== 1) return;
        if (el.hasAttribute('data-submit-on-change') && el.form) el.form.submit();
        var name = el.getAttribute('data-change-action');
        if (name) call(name, [el]);
    });

    document.addEventListener('keyup', function (event) {
        var el = event.target;
        var name = el && el.nodeType === 1 && el.getAttribute('data-keyup-action');
        if (name) call(name, [event]);
    });

    document.addEventListener('submit', function (event) {
        var form = event.target;
        var message = form && form.getAttribute && form.getAttribute('data-confirm');
        if (message && !window.confirm(message)) event.preventDefault();
    });
})();
