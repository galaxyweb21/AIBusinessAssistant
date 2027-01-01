/* Supermarket-style POS behaviour: cart drawer, floating cart bar, in-cart badges on product cards.
   It only observes the existing POS script's DOM (ids #cartItems, #hiddenCartInputs, #cartCount ...) and
   never touches the cart data, so sale completion, voice commands and shortcuts work exactly as before. */
(function () {
    'use strict';
    var panel = document.getElementById('cartPanel');
    if (!panel) return;

    var body = document.body;
    body.classList.add('pos-page');
    function navHeight() {
        var nav = document.querySelector('.navbar-pro');
        document.documentElement.style.setProperty('--pos-nav-h', (nav ? Math.round(nav.getBoundingClientRect().height) : 64) + 'px');
    }
    navHeight(); window.addEventListener('resize', navHeight);
    var backdrop = document.createElement('div');
    backdrop.className = 'pos-cart-backdrop'; backdrop.id = 'cartBackdrop';
    // Fixed-position UI must live directly under <body> (an ancestor with a transform would trap it).
    body.appendChild(backdrop);
    body.appendChild(panel);

    function text(id) { var el = document.getElementById(id); return el ? el.textContent.trim() : ''; }
    function isOpen() { return body.classList.contains('pos-cart-open'); }

    var lastFocus = null;
    function openCart() {
        if (isOpen()) return;
        lastFocus = document.activeElement;
        body.classList.add('pos-cart-open');
        panel.setAttribute('role', 'dialog'); panel.setAttribute('aria-modal', 'true'); panel.setAttribute('aria-label', 'Current order');
        var first = panel.querySelector('#openCheckoutBtn:not([disabled]), .pos-cart-close');
        if (first) setTimeout(function () { first.focus({ preventScroll: true }); }, 280);
    }
    function closeCart() {
        if (!isOpen()) return;
        body.classList.remove('pos-cart-open');
        if (lastFocus && lastFocus.focus) { try { lastFocus.focus({ preventScroll: true }); } catch (e) { /* ignore */ } }
    }
    function toggleCart() { isOpen() ? closeCart() : openCart(); }
    window.POSCart = { open: openCart, close: closeCart, toggle: toggleCart, isOpen: isOpen };

    // close button in the cart header
    var headerRow = panel.querySelector('.pos-cart-header-row');
    if (headerRow) {
        var close = document.createElement('button');
        close.type = 'button'; close.className = 'pos-cart-close'; close.setAttribute('aria-label', 'Close cart');
        close.innerHTML = '<i class="fas fa-xmark" aria-hidden="true"></i>';
        close.addEventListener('click', closeCart);
        headerRow.appendChild(close);
    }
    backdrop.addEventListener('click', closeCart);
    document.addEventListener('keydown', function (e) {
        if (e.key === 'Escape' && isOpen()) { e.stopPropagation(); closeCart(); }
    }, true);
    // starting checkout (button, F2, or voice) hands over to the checkout dialog
    var openCheckout = document.getElementById('openCheckoutBtn');
    if (openCheckout) openCheckout.addEventListener('click', function () { setTimeout(closeCart, 0); });

    // sticky search + category bar, with the cart button inside it
    var bar = document.querySelector('.pos-command-bar'), pills = document.getElementById('categoryPills');
    if (bar) {
        var head = document.createElement('div');
        head.className = 'pos-sticky-head';
        bar.parentNode.insertBefore(head, bar);
        head.appendChild(bar);
        if (pills) head.appendChild(pills);
        var top = document.createElement('button');
        top.type = 'button'; top.className = 'pos-cart-top'; top.id = 'cartTopBtn'; top.setAttribute('aria-label', 'Open cart');
        top.innerHTML = '<i class="fas fa-basket-shopping" aria-hidden="true"></i><span class="pos-cart-badge" id="cartTopCount">0</span><span class="pos-cart-top-total" id="cartTopTotal">GH¢0.00</span>';
        top.addEventListener('click', toggleCart);
        bar.appendChild(top);
    }

    // floating bar (always reachable, the primary way to open the cart on phones)
    var fab = document.createElement('button');
    fab.type = 'button'; fab.className = 'pos-cart-bar'; fab.id = 'viewCartBar'; fab.hidden = true;
    fab.innerHTML = '<span class="bar-left"><i class="fas fa-basket-shopping" aria-hidden="true"></i><span>View cart</span><span class="bar-count" id="barCount">0</span></span><span class="bar-total" id="barTotal">GH¢0.00</span>';
    fab.addEventListener('click', openCart);
    body.appendChild(fab);

    // keep everything in step with the cart the POS script renders
    var lastCount = 0;
    function sync() {
        var count = parseInt(text('cartCount'), 10) || 0, total = text('checkoutActionTotal') || text('modalGrandTotal') || '';
        var set = function (id, v) { var el = document.getElementById(id); if (el && el.textContent !== v) el.textContent = v; };
        set('cartTopCount', String(count)); set('cartTopTotal', total); set('barCount', String(count)); set('barTotal', total);
        fab.hidden = count === 0 && !isOpen();
        if (count > lastCount) { fab.classList.remove('bump'); void fab.offsetWidth; fab.classList.add('bump'); }
        lastCount = count;
        // badges on product cards
        var qty = {};
        var inputs = document.querySelectorAll('#hiddenCartInputs input');
        for (var i = 0; i + 1 < inputs.length; i += 2) qty[inputs[i].value] = (qty[inputs[i].value] || 0) + (parseInt(inputs[i + 1].value, 10) || 0);
        document.querySelectorAll('.enterprise-product-card[data-product-id]').forEach(function (card) {
            var n = qty[card.dataset.productId] || 0, badge = card.querySelector('.in-cart-badge');
            card.classList.toggle('in-cart', n > 0);
            if (n > 0) {
                if (!badge) { badge = document.createElement('span'); badge.className = 'in-cart-badge'; card.appendChild(badge); }
                if (badge.textContent !== String(n)) { badge.textContent = String(n); badge.style.animation = 'none'; void badge.offsetWidth; badge.style.animation = ''; }
            } else if (badge) { badge.remove(); }
        });
    }
    var pending = false;
    function schedule() { if (pending) return; pending = true; requestAnimationFrame(function () { pending = false; sync(); }); }
    var mo = new MutationObserver(schedule);
    ['cartItems', 'hiddenCartInputs', 'cartCount', 'checkoutActionTotal'].forEach(function (id) {
        var el = document.getElementById(id); if (el) mo.observe(el, { childList: true, characterData: true, subtree: true });
    });
    var grid = document.getElementById('productGrid');
    if (grid) mo.observe(grid, { childList: true });      // new cards (load more / filters) get their badges
    sync();
})();
