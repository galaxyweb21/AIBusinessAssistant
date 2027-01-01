/* Stock take counting page: live difference, search / barcode-scan to jump to a product, "only not counted". */
(function () {
    'use strict';
    var table = document.getElementById('stTable');
    if (!table) return;
    var rows = Array.prototype.slice.call(table.tBodies[0].rows);
    var search = document.getElementById('stSearch');
    var only = document.getElementById('stOnlyUncounted');
    var counter = document.getElementById('stCounted');

    function input(row) { return row.querySelector('.st-input'); }

    function diff(row) {
        var box = row.querySelector('.st-diff'), v = input(row).value.trim();
        if (v === '') { box.textContent = '-'; box.className = 'st-diff text-muted'; return; }
        var d = parseInt(v, 10) - parseInt(row.querySelector('[data-expected]').getAttribute('data-expected'), 10);
        if (isNaN(d)) { box.textContent = '?'; box.className = 'st-diff text-muted'; return; }
        box.textContent = d === 0 ? 'OK' : (d > 0 ? '+' + d : String(d));
        box.className = 'st-diff ' + (d > 0 ? 'pos' : d < 0 ? 'neg' : 'text-muted');
    }

    function tally() {
        var n = rows.filter(function (r) { return input(r).value.trim() !== ''; }).length;
        if (counter) counter.textContent = n;
    }

    function filter() {
        var q = (search.value || '').trim().toLowerCase();
        rows.forEach(function (r) {
            var show = (!q || r.getAttribute('data-search').indexOf(q) !== -1) && (!only.checked || input(r).value.trim() === '');
            r.style.display = show ? '' : 'none';
        });
    }

    rows.forEach(function (r) {
        diff(r);
        input(r).addEventListener('input', function () { diff(r); tally(); if (only.checked) filter(); });
        input(r).addEventListener('keydown', function (e) {          // Enter moves to the next visible box, like a scanner expects
            if (e.key !== 'Enter') return;
            e.preventDefault();
            var next = rows.slice(rows.indexOf(r) + 1).filter(function (x) { return x.style.display !== 'none'; })[0];
            if (next) { input(next).focus(); input(next).select(); } else { search.focus(); search.select(); }
        });
    });
    search.addEventListener('input', filter);
    only.addEventListener('change', filter);
    search.addEventListener('keydown', function (e) {                // scan a barcode (or type a name) and press Enter
        if (e.key !== 'Enter') return;
        e.preventDefault();
        var visible = rows.filter(function (r) { return r.style.display !== 'none'; });
        if (visible.length >= 1) { input(visible[0]).focus(); input(visible[0]).select(); }
    });
    tally();
})();
