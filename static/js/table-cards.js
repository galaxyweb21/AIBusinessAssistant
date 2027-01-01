/* Copies each column heading onto its cells (data-label) so mobile-cards.css can show it on phones. */
(function () {
    'use strict';
    function label(table) {
        var heads = table.querySelectorAll('thead tr:last-child th');
        if (!heads.length) return;
        var names = Array.prototype.map.call(heads, function (th) { return (th.textContent || '').replace(/\s+/g, ' ').trim(); });
        table.querySelectorAll('tbody tr').forEach(function (row) {
            if (row.children.length !== names.length) return;            // empty-state rows, grouped rows
            Array.prototype.forEach.call(row.children, function (cell, i) {
                if (!cell.hasAttribute('data-label')) cell.setAttribute('data-label', names[i]);
            });
        });
    }
    function init() {
        document.querySelectorAll('table.mobile-cards').forEach(function (table) {
            label(table);
            var body = table.querySelector('tbody');
            if (body && window.MutationObserver) new MutationObserver(function () { label(table); }).observe(body, { childList: true });
        });
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})();
