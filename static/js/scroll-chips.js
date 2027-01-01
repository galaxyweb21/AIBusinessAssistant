/* Swipeable filter rows (data-scroll-chips): keep the chosen chip in view and fade the edge that has more to scroll to. */
(function () {
    'use strict';
    function edges(row) {
        var max = row.scrollWidth - row.clientWidth;
        row.classList.toggle('can-scroll-left', row.scrollLeft > 4);
        row.classList.toggle('can-scroll-right', row.scrollLeft < max - 4);
    }
    function reveal(row, chip) {
        if (!chip || !chip.scrollIntoView) return;
        var reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
        chip.scrollIntoView({ inline: 'center', block: 'nearest', behavior: reduce ? 'auto' : 'smooth' });
    }
    function init() {
        document.querySelectorAll('[data-scroll-chips]').forEach(function (row) {
            row.addEventListener('scroll', function () { edges(row); }, { passive: true });
            row.addEventListener('click', function (event) {
                var chip = event.target.closest && event.target.closest('a, button');
                if (chip && row.contains(chip)) setTimeout(function () { reveal(row, chip); }, 0);
            });
            window.addEventListener('resize', function () { edges(row); });
            var active = row.querySelector('.active, [aria-current], [aria-pressed="true"]');
            if (active) { row.scrollLeft = Math.max(0, active.offsetLeft - (row.clientWidth - active.offsetWidth) / 2); }
            edges(row);
        });
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})();
