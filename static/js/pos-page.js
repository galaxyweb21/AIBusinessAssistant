/* =========================================================
   ENTERPRISE POS — MAIN SCRIPT
   ========================================================= */
(function () {
    'use strict';

    let cart = [];
    let selectedPaymentMethod = null;
    let activeCategory = '';
    let currentPage = Number((window.POS_CONFIG || {}).currentPage) || 1;
    let isLoadingMore = false;
    let lastDeletedItem = null;
    let undoTimeout = null;

    const CART_KEY = 'pos_cart';
    const CSRF = (document.querySelector('[name=csrfmiddlewaretoken]') || {}).value || '';

    function loadCart() {
        try {
            const raw = JSON.parse(localStorage.getItem(CART_KEY) || '[]');
            if (!Array.isArray(raw)) return [];
            return raw.filter(item => item && item.id != null && Number(item.quantity) > 0)
                .map(item => ({
                    id: String(item.id),
                    name: String(item.name || 'Product'),
                    price: Math.max(0, Number(item.price) || 0),
                    stock: Math.max(0, parseInt(item.stock, 10) || 0),
                    quantity: Math.max(1, parseInt(item.quantity, 10) || 1)
                }));
        } catch (e) {
            console.warn('Unable to restore POS cart:', e);
            return [];
        }
    }

    function saveCart() {
        try {
            localStorage.setItem(CART_KEY, JSON.stringify(cart));
        } catch (e) {
            console.warn('Unable to save POS cart:', e);
            toast('Cart is active but could not be saved for refresh.', 'error');
        }
    }

    function escapeCartText(value) {
        return String(value == null ? '' : value).replace(/[&<>"']/g, ch => ({
            '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
        }[ch]));
    }

    function toast(message, type = 'info', timeout = 3200) {
        const stack = document.getElementById('toastStack');
        if (!stack) return;

        const icons = { success: 'fa-circle-check', error: 'fa-circle-exclamation', info: 'fa-circle-info' };
        const el = document.createElement('div');
        el.className = `toast-msg ${type}`;
        el.innerHTML = `<i class="fas ${icons[type] || icons.info}"></i><div>${message}</div>`;
        stack.appendChild(el);

        setTimeout(() => {
            el.classList.add('leaving');
            setTimeout(() => el.remove(), 220);
        }, timeout);
    }

    function money(n) {
        return 'GH¢' + (Number(n) || 0).toFixed(2);
    }

    function setText(id, value) {
        const el = document.getElementById(id);
        if (el) el.textContent = value;
    }

    function getSubtotal() {
        return cart.reduce((sum, item) => sum + item.price * item.quantity, 0);
    }
    // Taxes and discounts: every ticked chip counts (all of them by default), each worked out on the subtotal and
    // rounded to the cent like the server does, so the screen and the receipt always agree.
    function r2(n) { return Math.round((n + Number.EPSILON) * 100) / 100; }
    function tickedCharges(rowId, idAttr) {
        return Array.prototype.filter.call(document.querySelectorAll('#' + rowId + ' .td-pill.active'), el => el.dataset[idAttr]);
    }
    // The server prices the cart (tax-inclusive prices, tax after discount, exempt products, category rules all live
    // there), so the screen asks it and shows exactly what the receipt will say. Until its answer arrives, a local sum
    // of the ticked chips (same rounding) keeps the numbers moving.
    const CFG = window.POS_CONFIG || {};
    let quote = null, quoteSig = '', quotePending = '', quoteTimer = null;
    function tickedIds() {
        return {
            taxes: tickedCharges('taxPillRow', 'taxId').map(el => el.dataset.taxId),
            discounts: tickedCharges('discountPillRow', 'discountId').map(el => el.dataset.discountId),
        };
    }
    function cartSignature() {
        const t = tickedIds();
        return cart.map(i => i.id + 'x' + i.quantity).join(',') + '|' + t.taxes.join(',') + '|' + t.discounts.join(',');
    }
    function requestQuote() {
        const sig = cartSignature();
        if (!CFG.quoteUrl || !cart.length || sig === quoteSig || sig === quotePending) return;
        quotePending = sig;
        clearTimeout(quoteTimer);
        quoteTimer = setTimeout(() => {
            const body = new URLSearchParams();
            cart.forEach(i => { body.append('product_id', i.id); body.append('quantity', i.quantity); });
            body.append('charges_mode', 'chips');
            const t = tickedIds();
            t.taxes.forEach(id => body.append('tax_ids', id));
            t.discounts.forEach(id => body.append('discount_ids', id));
            fetch(CFG.quoteUrl, { method: 'POST', credentials: 'same-origin', headers: { 'X-CSRFToken': CSRF }, body })
                .then(r => (r.ok ? r.json() : Promise.reject(r)))
                .then(data => {
                    quotePending = '';
                    quote = data; quoteSig = sig;
                    if (sig === cartSignature()) renderCart();
                })
                .catch(() => { quotePending = ''; });
        }, 80);
    }
    function localCharges() {
        const sub = getSubtotal();
        const inclusive = !!CFG.taxInclusive, afterDiscount = !!CFG.taxAfterDiscount;
        const discounts = tickedCharges('discountPillRow', 'discountId').map(el => ({
            name: el.dataset.name || 'Discount', rate: parseFloat(el.dataset.rate) || 0,
            amount: r2(sub * (parseFloat(el.dataset.rate) || 0) / 100),
        }));
        let discTotal = discounts.reduce((n, d) => n + d.amount, 0);
        if (discTotal > sub && discTotal > 0) {            // discounts never take a sale below zero
            discounts.forEach(d => { d.amount = r2(d.amount * sub / discTotal); });
            discTotal = discounts.reduce((n, d) => n + d.amount, 0);
        }
        const base = afterDiscount ? sub - discTotal : sub;
        const ticked = tickedCharges('taxPillRow', 'taxId');
        const combined = ticked.reduce((n, el) => n + (parseFloat(el.dataset.rate) || 0) / 100, 0);
        const taxes = ticked.map(el => {
            const rate = parseFloat(el.dataset.rate) || 0;
            const net = inclusive ? base / (1 + combined) : base;
            return { name: el.dataset.name || 'Tax', rate, amount: r2(net * rate / 100) };
        });
        const taxTotal = taxes.reduce((n, t) => n + t.amount, 0);
        return { taxes, discounts, inclusive, total: Math.max(0, sub - discTotal + (inclusive ? 0 : taxTotal)) };
    }
    function chargeLines() {
        const q = quote && quoteSig === cartSignature() ? quote : null;
        if (q) return { taxes: q.taxes, discounts: q.discounts, inclusive: q.inclusive, total: q.total };
        return localCharges();
    }
    function getTaxAmount() { return chargeLines().taxes.reduce((n, t) => n + t.amount, 0); }
    function getDiscountAmount() { return chargeLines().discounts.reduce((n, d) => n + d.amount, 0); }
    function getGrandTotal() { return chargeLines().total; }
    // The form sends exactly the ticked taxes and discounts.
    function syncChargeInputs() {
        const box = document.getElementById('chargeInputs');
        if (!box) return;
        const ids = tickedIds();
        box.innerHTML = ids.taxes.map(id => `<input type="hidden" name="tax_ids" value="${escapeCartText(id)}">`).join('') +
            ids.discounts.map(id => `<input type="hidden" name="discount_ids" value="${escapeCartText(id)}">`).join('');
    }
    function getCartCount() {
        return cart.reduce((n, item) => n + item.quantity, 0);
    }

    function selectProduct(id, name, price, stock, cardEl) {
        id = String(id);
        price = Number(price) || 0;
        stock = parseInt(stock, 10) || 0;

        if (stock <= 0) {
            toast('That item is out of stock', 'error');
            return;
        }

        const existing = cart.find(i => String(i.id) === id);
        if (existing) {
            if (existing.quantity >= stock) {
                toast('Maximum stock reached for this item', 'error');
                return;
            }
            existing.quantity += 1;
        } else {
            cart.push({ id, name, price, stock, quantity: 1 });
        }

        saveCart();
        renderCart();
        toast(`${name} added to cart`, 'success');

        if (cardEl) {
            cardEl.classList.add('just-added');
            setTimeout(() => cardEl.classList.remove('just-added'), 500);
        }
    }
    window.selectProduct = selectProduct;

    function increaseQty(index) {
        const item = cart[index];
        if (!item) return;
        if (item.quantity >= item.stock) {
            toast('Maximum stock reached', 'error');
            return;
        }
        item.quantity += 1;
        saveCart();
        renderCart();
    }
    window.increaseQty = increaseQty;

    function decreaseQty(index) {
        const item = cart[index];
        if (!item) return;
        item.quantity -= 1;
        if (item.quantity <= 0) cart.splice(index, 1);
        saveCart();
        renderCart();
    }
    window.decreaseQty = decreaseQty;

    function removeItem(index) {
        const item = cart[index];
        if (!item) return;
        lastDeletedItem = { item, index };

        const cartItems = document.querySelectorAll('.cart-item');
        if (cartItems[index]) cartItems[index].classList.add('removing');

        setTimeout(() => {
            cart.splice(index, 1);
            saveCart();
            renderCart();
            showUndoToast();
        }, 220);
    }
    window.removeItem = removeItem;

    function undoDelete() {
        if (!lastDeletedItem) return;
        cart.splice(lastDeletedItem.index, 0, lastDeletedItem.item);
        saveCart();
        renderCart();
        lastDeletedItem = null;
    }
    window.undoDelete = undoDelete;

    function showUndoToast() {
        const stack = document.getElementById('toastStack');
        if (!stack) return;

        const el = document.createElement('div');
        el.className = 'toast-msg info';
        el.innerHTML = `
            <i class="fas fa-trash"></i>
            <div>
                Item removed
                <button type="button"
                        data-action="undoDelete" data-remove-closest=".toast-msg"
                        style="margin-left:8px;border:none;background:var(--primary);color:#fff;
                               padding:4px 10px;border-radius:8px;cursor:pointer;font-size:11.5px;font-weight:700;">
                    Undo
                </button>
            </div>
        `;
        stack.appendChild(el);

        clearTimeout(undoTimeout);
        undoTimeout = setTimeout(() => {
            el.classList.add('leaving');
            setTimeout(() => el.remove(), 220);
            lastDeletedItem = null;
        }, 5000);
    }

    function renderCart() {
        const cartItems = document.getElementById('cartItems');
        const hiddenInputs = document.getElementById('hiddenCartInputs');
        if (!cartItems) return;

        cartItems.innerHTML = '';
        if (hiddenInputs) hiddenInputs.innerHTML = '';

        if (cart.length === 0) {
            cartItems.innerHTML = `
                <div class="pos-cart-empty">
                    <i class="fas fa-shopping-cart"></i>
                    <p style="margin:0;">Cart is empty</p>
                </div>`;
        }

        cart.forEach((item, index) => {
            cartItems.insertAdjacentHTML('beforeend', `
                <div class="cart-item" data-cart-index="${index}">
                    <div class="cart-item-top">
                        <div class="cart-product-title">${escapeCartText(item.name)}</div>
                        <button type="button" class="cart-remove-btn" data-action="removeItem" data-args="[${index}]" title="Remove item" aria-label="Remove ${escapeCartText(item.name)} from cart">
                            <i class="fas fa-trash" aria-hidden="true"></i>
                        </button>
                    </div>
                    <div class="cart-qty-row">
                        <div><span class="cart-product-meta">${money(item.price)} each</span><div class="cart-product-meta" style="margin-top:4px;color:var(--e-text);">Line total: ${money(item.price * item.quantity)}</div></div>
                        <div class="qty-controls" aria-label="Quantity controls for ${escapeCartText(item.name)}">
                            <button type="button" class="qty-btn" data-action="decreaseQty" data-args="[${index}]" aria-label="Decrease quantity" title="Decrease quantity">−</button>
                            <span class="qty-value" aria-live="polite">${item.quantity}</span>
                            <button type="button" class="qty-btn" data-action="increaseQty" data-args="[${index}]" aria-label="Increase quantity" title="Increase quantity">+</button>
                        </div>
                    </div>
                </div>
            `);

            if (hiddenInputs) {
                hiddenInputs.insertAdjacentHTML('beforeend', `
                    <input type="hidden" name="product_id" value="${item.id}">
                    <input type="hidden" name="quantity" value="${item.quantity}">
                `);
            }
        });

        const subtotal = getSubtotal();
        const taxAmount = getTaxAmount();
        const discountAmount = getDiscountAmount();
        const grandTotal = getGrandTotal();
        const count = getCartCount();

        setText('cartCount', count);
        setText('cartSubtotal', money(subtotal));
        setText('modalTax', money(taxAmount));
        setText('modalDiscount', money(discountAmount));
        setText('modalGrandTotal', money(grandTotal));
        setText('headerCartCount', count);
        setText('cartHeaderCount', `${count} ${count === 1 ? 'item' : 'items'}`);
        setText('floatingCartCount', count);
        setText('floatingCheckoutTotal', money(grandTotal));
        setText('checkoutActionTotal', money(grandTotal));
        setText('checkoutHeaderTotal', money(grandTotal));
        setText('checkoutTotalDisplay', money(grandTotal));

        syncChargeInputs();
        requestQuote();
        renderReceiptPreview(subtotal, taxAmount, discountAmount, grandTotal);
        calculateBalance();

        const openBtn = document.getElementById('openCheckoutBtn');
        const floatBtn = document.getElementById('floatingCheckoutBtn');
        if (openBtn) openBtn.disabled = cart.length === 0;
        if (floatBtn) floatBtn.disabled = cart.length === 0;
    }

    function renderReceiptPreview(subtotal, taxAmount, discountAmount, grandTotal) {
        const lines = document.getElementById('receiptLines');
        if (!lines) return;

        if (cart.length === 0) {
            lines.innerHTML = `<div class="receipt-line muted">Cart is empty</div>`;
            setText('receiptGrandTotal', money(0));
            return;
        }

        let html = cart.map(item => `
            <div class="receipt-line muted">
                <span>${escapeCartText(item.name)} × ${item.quantity}</span>
                <span>${money(item.price * item.quantity)}</span>
            </div>
        `).join('');

        html += `<div class="receipt-divider"></div>`;
        html += `<div class="receipt-line"><span>Subtotal</span><span>${money(subtotal)}</span></div>`;
        const lines2 = chargeLines();
        lines2.taxes.forEach(t => {
            html += `<div class="receipt-line"><span>${escapeCartText(t.name)} (${t.rate}%)${lines2.inclusive ? ' <small>included</small>' : ''}</span><span>${money(t.amount)}</span></div>`;
        });
        lines2.discounts.forEach(d => {
            html += `<div class="receipt-line"><span>${escapeCartText(d.name)} (${d.rate}%)</span><span>-${money(d.amount)}</span></div>`;
        });
        lines.innerHTML = html;
        setText('receiptGrandTotal', money(grandTotal));
    }

    function calculateBalance() {
        const total = getGrandTotal();
        const paidInput = document.getElementById('amountPaid');
        const el = document.getElementById('balanceDisplay');
        if (!el) return;

        const paid = parseFloat((paidInput && paidInput.value) || 0) || 0;
        const balance = paid - total;

        if (balance >= 0) {
            el.textContent = `Change: ${money(balance)}`;
            el.classList.remove('negative');
        } else {
            el.textContent = `Owed: ${money(Math.abs(balance))}`;
            el.classList.add('negative');
        }
    }

    function buildQuickCashButtons() {
        const grid = document.getElementById('quickCashGrid');
        if (!grid) return;

        const total = getGrandTotal();
        const roundedUp = Math.ceil(total / 5) * 5;

        const presets = [
            { label: 'Exact', value: total },
            { label: money(roundedUp), value: roundedUp },
            { label: money(roundedUp + 10), value: roundedUp + 10 },
            { label: money(roundedUp + 20), value: roundedUp + 20 }
        ];

        grid.innerHTML = presets.map(p => `
            <button type="button" class="quick-cash-btn" data-amount="${p.value}">${p.label}</button>
        `).join('');

        grid.querySelectorAll('.quick-cash-btn').forEach(btn => {
            btn.addEventListener('click', () => {
                const input = document.getElementById('amountPaid');
                if (input) {
                    input.value = parseFloat(btn.dataset.amount).toFixed(2);
                    calculateBalance();
                }
            });
        });
    }

    function bindPaymentPills() {
        const nativePayment = document.getElementById('id_payment_method');

        document.querySelectorAll('.pay-method-pill').forEach(pill => {
            pill.addEventListener('click', function () {
                document.querySelectorAll('.pay-method-pill').forEach(p => p.classList.remove('active'));
                this.classList.add('active');

                selectedPaymentMethod = this.dataset.method;
                if (nativePayment) nativePayment.value = selectedPaymentMethod;

                const cashPanel = document.getElementById('cashPanel');
                const referencePanel = document.getElementById('referencePanel');
                const referenceLabel = document.getElementById('referenceLabel');

                if (selectedPaymentMethod === 'Cash') {
                    if (cashPanel) cashPanel.style.display = 'block';
                    if (referencePanel) referencePanel.style.display = 'none';
                    buildQuickCashButtons();
                } else {
                    if (cashPanel) cashPanel.style.display = 'none';
                    if (referencePanel) referencePanel.style.display = 'block';
                    if (referenceLabel) {
                        referenceLabel.textContent =
                            selectedPaymentMethod === 'Mobile Money' ? 'Mobile Money Reference' :
                            selectedPaymentMethod === 'Card' ? 'Card Reference / Last 4 Digits' :
                            'Bank Transfer Reference';
                    }
                }
            });
        });
    }

    // A tax or discount chip switches on and off; the "No Tax" / "None" chip switches the whole row off.
    function bindChargePills(rowId, idAttr) {
        const row = document.querySelectorAll('#' + rowId + ' .td-pill');
        function refreshNone() {
            row.forEach(p => { if (!p.dataset[idAttr]) p.classList.toggle('active', tickedCharges(rowId, idAttr).length === 0); });
        }
        row.forEach(pill => {
            pill.addEventListener('click', function () {
                if (!this.dataset[idAttr]) {
                    row.forEach(p => p.classList.remove('active'));
                } else {
                    this.classList.toggle('active');
                }
                refreshNone();
                renderCart();
            });
        });
        refreshNone();
    }
    function bindTaxPills() { bindChargePills('taxPillRow', 'taxId'); }
    function bindDiscountPills() { bindChargePills('discountPillRow', 'discountId'); }

    function handleBarcodeScan(code) {
        code = (code || '').trim();
        if (!code) return;

        const itemEl = document.querySelector(`.product-item[data-barcode="${code}"]`);
        if (itemEl) {
            const card = itemEl.querySelector('.enterprise-product-card');
            if (card) card.click();
            return;
        }

        fetch(`${window.POS_CONFIG.barcodeUrl}?barcode=${encodeURIComponent(code)}`, {
            headers: { 'X-Requested-With': 'XMLHttpRequest' },
            credentials: 'same-origin'
        })
            .then(r => r.ok ? r.json() : Promise.reject())
            .then(data => {
                if (data.success) {
                    selectProduct(data.product.id, data.product.name, data.product.price, data.product.stock);
                } else {
                    toast('Product not found for that barcode', 'error');
                }
            })
            .catch(() => toast('Barcode lookup failed', 'error'));
    }

    function openCheckout() {
        if (!Array.isArray(cart) || cart.length === 0) {
            toast('Your cart is empty', 'error');
            return;
        }
        renderCart();
        const overlay = document.getElementById('checkoutOverlay');
        if (!overlay) {
            toast('Checkout could not be opened. Please refresh the page and try again.', 'error');
            console.error('POS checkout overlay #checkoutOverlay is missing.');
            return;
        }

        if (overlay.parentElement !== document.body) document.body.appendChild(overlay);
        overlay.classList.add('open');
        overlay.setAttribute('aria-hidden', 'false');
        const overlayStyles = {
            position: 'fixed', inset: '0', top: '0', right: '0', bottom: '0', left: '0',
            width: '100vw', height: '100vh', maxWidth: 'none', maxHeight: 'none',
            zIndex: '2147483000', display: 'flex', alignItems: 'center',
            justifyContent: 'center', padding: 'clamp(8px, 2vw, 24px)',
            margin: '0', boxSizing: 'border-box',
            background: 'rgba(5, 10, 22, .76)', backdropFilter: 'blur(7px)',
            overflowX: 'hidden', overflowY: 'auto', visibility: 'visible', opacity: '1'
        };
        Object.entries(overlayStyles).forEach(([property, value]) => {
            overlay.style.setProperty(property.replace(/[A-Z]/g, m => '-' + m.toLowerCase()), value, 'important');
        });
        const checkoutPanel = overlay.querySelector('.checkout-panel');
        if (checkoutPanel) {
            checkoutPanel.style.setProperty('position', 'relative', 'important');
            checkoutPanel.style.setProperty('margin', 'auto', 'important');
            checkoutPanel.style.setProperty('width', 'min(980px, 100%)', 'important');
            checkoutPanel.style.setProperty('max-height', 'min(92vh, 900px)', 'important');
            checkoutPanel.style.setProperty('overflow', 'hidden', 'important');
            checkoutPanel.style.setProperty('flex-shrink', '0', 'important');
        }
        document.body.classList.add('pos-checkout-open');
        const paidInput = document.getElementById('amountPaid');
        if (paidInput) window.setTimeout(() => paidInput.focus(), 60);
    }

    function closeCheckout() {
        const overlay = document.getElementById('checkoutOverlay');
        if (overlay) {
            overlay.classList.remove('open');
            overlay.setAttribute('aria-hidden', 'true');
            overlay.style.setProperty('display', 'none', 'important');
        }
        document.body.classList.remove('pos-checkout-open');
    }

    function openCustomerPanel() {
        const overlay = document.getElementById('customerOverlay');
        if (overlay) overlay.classList.add('open');
    }

    function closeCustomerPanel() {
        const overlay = document.getElementById('customerOverlay');
        if (overlay) overlay.classList.remove('open');
    }

    function submitCustomer() {
        const btn = document.getElementById('customerSubmitBtn');
        const name = (document.getElementById('customer_name').value || '').trim();
        const phone = (document.getElementById('customer_phone').value || '').trim();
        const email = (document.getElementById('customer_email').value || '').trim();

        if (!name) {
            toast('Customer name is required', 'error');
            return;
        }
        if (!phone && !email) {
            toast('Phone or email is required', 'error');
            return;
        }

        btn.disabled = true;
        btn.innerHTML = '<i class="fas fa-spinner fa-spin"></i> Processing…';

        fetch(window.POS_CONFIG.customerUrl, {
            method: 'POST',
            headers: {
                'X-CSRFToken': CSRF,
                'Content-Type': 'application/x-www-form-urlencoded',
                'X-Requested-With': 'XMLHttpRequest'
            },
            credentials: 'same-origin',
            body: new URLSearchParams({ name, phone, email })
        })
            .then(r => r.ok ? r.json() : Promise.reject())
            .then(data => {
                if (data.status === 'error') {
                    toast(data.message || 'Failed to save customer', 'error');
                    return;
                }

                const select = document.getElementById('id_customer');
                if (select) {
                    let opt = select.querySelector(`option[value="${data.customer_id}"]`);
                    if (!opt) {
                        opt = new Option(data.customer_name, data.customer_id, true, true);
                        select.add(opt);
                    }
                    select.value = data.customer_id;
                }
                setText('selectedCustomerName', data.customer_name);
                toast(`Customer ${data.customer_name} selected`, 'success');
                setTimeout(closeCustomerPanel, 400);
            })
            .catch(() => toast('Failed to save customer', 'error'))
            .finally(() => {
                btn.disabled = false;
                btn.innerHTML = 'Continue <i class="fas fa-arrow-right"></i>';
            });
    }

    function normalize(t) { return (t || '').toLowerCase().trim(); }

    function applyProductFilters() {
        const q = normalize((document.getElementById('productSearchInput') || {}).value);
        document.querySelectorAll('.product-item').forEach(item => {
            const name = normalize(item.dataset.name);
            const barcode = normalize(item.dataset.barcode);
            const sku = normalize(item.dataset.sku);
            const cat = item.dataset.category || '';

            const matchesQuery = !q || name.includes(q) || barcode.includes(q) || sku.includes(q);
            const matchesCategory = !activeCategory || cat === activeCategory;

            item.style.display = (matchesQuery && matchesCategory) ? '' : 'none';
        });
    }

    function debounce(fn, delay) {
        let t;
        return function (...args) {
            clearTimeout(t);
            t = setTimeout(() => fn.apply(this, args), delay);
        };
    }

    function loadMoreProducts() {
        if (isLoadingMore) return;
        const btn = document.getElementById('loadMoreBtn');
        const skeleton = document.getElementById('skeletonRow');
        const grid = document.getElementById('productGrid');
        if (!btn || !grid) return;

        isLoadingMore = true;
        const originalLabel = btn.dataset.originalLabel || 'Load More Products';
        btn.dataset.originalLabel = originalLabel;
        btn.disabled = true;
        btn.innerHTML = '<i class="fas fa-spinner fa-spin" aria-hidden="true"></i> Loading products…';
        if (skeleton) skeleton.style.display = 'grid';

        const requestedPage = currentPage + 1;
        const url = new URL(window.location.href);
        url.searchParams.set('page', String(requestedPage));

        fetch(url.toString(), {
            headers: { 'X-Requested-With': 'XMLHttpRequest' },
            credentials: 'same-origin'
        })
            .then(response => response.ok ? response.json() : Promise.reject(new Error('Request failed')))
            .then(data => {
                if (data.html) grid.insertAdjacentHTML('beforeend', data.html);
                currentPage = requestedPage;
                applyProductFilters();

                const count = document.querySelectorAll('#productGrid .product-item').length;
                const shown = document.getElementById('productsShownCount');
                if (shown) shown.textContent = String(count);

                if (!data.has_next) {
                    const wrapper = btn.closest('.pos-load-more-wrap');
                    if (wrapper) wrapper.remove();
                    else btn.remove();
                } else {
                    btn.disabled = false;
                    btn.innerHTML = '<i class="fas fa-chevron-down" aria-hidden="true"></i> Load More Products';
                }
            })
            .catch(() => {
                btn.disabled = false;
                btn.innerHTML = '<i class="fas fa-rotate-right" aria-hidden="true"></i> Try Again';
                toast('Could not load more products. Please try again.', 'error');
            })
            .finally(() => {
                isLoadingMore = false;
                if (skeleton) skeleton.style.display = 'none';
            });
    }

    function bindViewToggles() {
        const gridBtn = document.getElementById('gridViewBtn');
        const listBtn = document.getElementById('listViewBtn');
        const grid = document.getElementById('productGrid');

        if (!grid) return;
        if (gridBtn) gridBtn.addEventListener('click', () => {
            grid.classList.remove('list-mode');
            gridBtn.classList.add('active');
            if (listBtn) listBtn.classList.remove('active');
        });
        if (listBtn) listBtn.addEventListener('click', () => {
            grid.classList.add('list-mode');
            listBtn.classList.add('active');
            if (gridBtn) gridBtn.classList.remove('active');
        });
    }

    function animateCounter(el) {
        if (!el) return;
        const target = parseFloat(el.dataset.target || 0) || 0;
        const currency = el.dataset.currency === 'true';
        const duration = 900;
        const start = performance.now();

        function tick(now) {
            const progress = Math.min((now - start) / duration, 1);
            const eased = 1 - Math.pow(1 - progress, 3);
            const value = target * eased;
            el.textContent = currency ? money(value) : Math.round(value);
            if (progress < 1) requestAnimationFrame(tick);
        }
        requestAnimationFrame(tick);
    }

    function bindKeyboard() {
        let buffer = '';
        let bufferTimer = null;

        document.addEventListener('keydown', function (e) {
            const tag = (document.activeElement && document.activeElement.tagName || '').toLowerCase();
            const typing = tag === 'input' || tag === 'textarea' || tag === 'select';

            if (e.key === 'Escape') {
                closeCheckout();
                closeCustomerPanel();
                return;
            }

            if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
                const overlay = document.getElementById('checkoutOverlay');
                if (overlay && overlay.classList.contains('open')) {
                    document.getElementById('completeSaleBtn').click();
                }
                return;
            }

            if (e.key === 'F2') {
                e.preventDefault();
                openCheckout();
                return;
            }

            if (typing) return;

            if (e.key === '/') {
                e.preventDefault();
                const s = document.getElementById('productSearchInput');
                if (s) s.focus();
                return;
            }

            if (bufferTimer) clearTimeout(bufferTimer);

            if (e.key === 'Enter') {
                if (buffer.length > 0) handleBarcodeScan(buffer);
                buffer = '';
                return;
            }
            if (e.key.length === 1) buffer += e.key;

            bufferTimer = setTimeout(() => { buffer = ''; }, 180);
        });
    }

    function bindEvents() {
        const liveDate = document.getElementById('liveDate');
        if (liveDate) {
            liveDate.textContent = new Date().toLocaleDateString(undefined, {
                weekday: 'short', month: 'short', day: 'numeric'
            });
        }

        const search = document.getElementById('productSearchInput');
        if (search) search.addEventListener('input', debounce(applyProductFilters, 180));

        const categorySelect = document.getElementById('categoryFilter');
        if (categorySelect) {
            categorySelect.addEventListener('change', function () {
                activeCategory = this.value || '';
                document.querySelectorAll('#categoryPills .pos-pill').forEach(p => {
                    p.classList.toggle('active', p.dataset.category === activeCategory);
                });
                applyProductFilters();
            });
        }

        document.querySelectorAll('#categoryPills .pos-pill').forEach(pill => {
            pill.addEventListener('click', function () {
                activeCategory = this.dataset.category || '';
                document.querySelectorAll('#categoryPills .pos-pill').forEach(p => p.classList.remove('active'));
                this.classList.add('active');
                if (categorySelect) categorySelect.value = activeCategory;
                applyProductFilters();
            });
        });

        const manualBarcode = document.getElementById('manualBarcodeInput');
        if (manualBarcode) {
            manualBarcode.addEventListener('keydown', function (e) {
                if (e.key === 'Enter') {
                    e.preventDefault();
                    handleBarcodeScan(this.value);
                    this.value = '';
                }
            });
        }

        const openBtn = document.getElementById('openCheckoutBtn');
        const floatBtn = document.getElementById('floatingCheckoutBtn');
        const closeBtn = document.getElementById('closeCheckoutBtn');
        if (openBtn) openBtn.addEventListener('click', openCheckout);
        if (floatBtn) floatBtn.addEventListener('click', openCheckout);
        if (closeBtn) closeBtn.addEventListener('click', closeCheckout);

        const openCustomer = document.getElementById('openCustomerBtn');
        const closeCustomer = document.getElementById('closeCustomerBtn');
        const cancelCustomer = document.getElementById('cancelCustomerBtn');
        if (openCustomer) openCustomer.addEventListener('click', openCustomerPanel);
        if (closeCustomer) closeCustomer.addEventListener('click', closeCustomerPanel);
        if (cancelCustomer) cancelCustomer.addEventListener('click', closeCustomerPanel);

        const submitCust = document.getElementById('customerSubmitBtn');
        if (submitCust) submitCust.addEventListener('click', submitCustomer);

        const checkoutOverlay = document.getElementById('checkoutOverlay');
        const customerOverlay = document.getElementById('customerOverlay');
        [checkoutOverlay, customerOverlay].forEach(function (overlay) {
            if (!overlay) return;
            overlay.addEventListener('click', function (event) {
                if (event.target === overlay) {
                    event.preventDefault();
                    event.stopPropagation();
                }
            });
        });

        const amountPaid = document.getElementById('amountPaid');
        if (amountPaid) amountPaid.addEventListener('input', calculateBalance);

        const proformaBtn = document.getElementById('proformaBtn');
        if (proformaBtn) proformaBtn.addEventListener('click', function () {
            const saleType = document.getElementById('saleType');
            if (saleType) saleType.value = 'Proforma';
            const form = document.getElementById('checkoutForm');
            if (form) form.requestSubmit ? form.requestSubmit() : form.submit();
        });
        const completeBtn = document.getElementById('completeSaleBtn');
        if (completeBtn) completeBtn.addEventListener('click', function () {
            const saleType = document.getElementById('saleType');
            if (saleType) saleType.value = 'Completed';
        });

        // FIX: form submit guard with double-click protection.
        // Cart is only cleared by the receipt page (on success),
        // NOT here — a failed sale must not lose the cart.
        const checkoutForm = document.getElementById('checkoutForm');
        if (checkoutForm) {
            let submitting = false;
            checkoutForm.addEventListener('submit', function (e) {
                if (submitting) { e.preventDefault(); return; }

                const payment = (document.getElementById('id_payment_method') || {}).value;
                if (!payment) {
                    e.preventDefault();
                    toast('Select a payment method', 'error');
                    return;
                }
                if (cart.length === 0) {
                    e.preventDefault();
                    toast('Your cart is empty', 'error');
                    return;
                }

                submitting = true;

                // Open the document tab now (inside the click gesture) so popup
                // blockers allow it; the server tells us what to load after the sale.
                try {
                    const docTab = window.open('', 'posDocWindow');
                    if (docTab) {
                        docTab.document.title = 'Preparing document…';
                        docTab.document.body.innerHTML = '<p style="font-family:sans-serif;padding:24px">Preparing your document…</p>';
                        sessionStorage.setItem('posDocTabPending', '1');
                    }
                } catch (err) { /* blocked: fallback link is shown after the sale */ }

                const complete = document.getElementById('completeSaleBtn');
                const proforma = document.getElementById('proformaBtn');
                [complete, proforma].forEach(function (btn) {
                    if (btn) {
                        btn.disabled = true;
                        btn.dataset.originalHtml = btn.innerHTML;
                        btn.innerHTML = '<i class="fas fa-spinner fa-spin"></i> Processing…';
                    }
                });

                // Safety net: re-enable after 15s if navigation doesn't happen.
                setTimeout(function () {
                    submitting = false;
                    [complete, proforma].forEach(function (btn) {
                        if (btn && btn.dataset.originalHtml) {
                            btn.disabled = false;
                            btn.innerHTML = btn.dataset.originalHtml;
                        }
                    });
                }, 15000);
            });
        }

        const loadMore = document.getElementById('loadMoreBtn');
        if (loadMore) loadMore.addEventListener('click', loadMoreProducts);

        bindViewToggles();
    }

    // After a sale the server sends us back here with the receipt/pro-forma URL.
    // Load it into the blank tab opened at submit time; the POS page itself stays
    // a fresh page with an empty cart. A failed sale leaves no URL, so the unused
    // blank tab is closed and the cart is preserved.
    function handlePostSaleDocument() {
        let pending = false;
        try { pending = sessionStorage.getItem('posDocTabPending') === '1'; sessionStorage.removeItem('posDocTabPending'); } catch (e) {}
        const holder = document.getElementById('posOpenDocument');
        let url = null;
        try { url = holder ? JSON.parse(holder.textContent) : null; } catch (e) {}

        if (!url) {
            if (pending) { try { const w = window.open('', 'posDocWindow'); if (w) w.close(); } catch (e) {} }
            return;
        }
        try { localStorage.removeItem(CART_KEY); } catch (e) {}
        let tab = null;
        try { tab = window.open(url, 'posDocWindow'); } catch (e) {}
        if (tab) { try { tab.focus(); } catch (e) {} return; }
        // Popup blocked: offer a one-click link instead of replacing this page.
        const bar = document.createElement('div');
        bar.setAttribute('role', 'status');
        bar.style.cssText = 'position:fixed;left:50%;bottom:24px;transform:translateX(-50%);z-index:99999;background:#111827;color:#fff;padding:12px 18px;border-radius:10px;box-shadow:0 8px 24px rgba(0,0,0,.3);font-size:14px';
        const a = document.createElement('a');
        a.href = url; a.target = '_blank'; a.rel = 'noopener'; a.textContent = 'Open receipt / invoice';
        a.style.cssText = 'color:#93c5fd;font-weight:700;margin-left:8px';
        bar.append('Your document is ready.', a);
        a.addEventListener('click', function () { bar.remove(); });
        document.body.appendChild(bar);
    }

    function bootPOS() {
        ['checkoutOverlay', 'customerOverlay'].forEach(function (id) {
            const overlay = document.getElementById(id);
            if (overlay && overlay.parentElement !== document.body) document.body.appendChild(overlay);
        });
        handlePostSaleDocument();
        cart = loadCart();

        cart.forEach(item => {
            const productEl = document.querySelector(`.product-item[data-product-id="${item.id}"]`);
            if (productEl) {
                const card = productEl.querySelector('.enterprise-product-card');
                if (card && card.dataset.originalStock) {
                    item.stock = parseInt(card.dataset.originalStock, 10) || item.stock;
                }
            }
        });

        document.querySelectorAll('[data-target]').forEach(animateCounter);
        renderCart();

        bindPaymentPills();
        bindTaxPills();
        bindDiscountPills();
        bindEvents();
        bindKeyboard();
        applyProductFilters();
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', bootPOS, { once: true });
    } else {
        bootPOS();
    }

    window.POS = {
        toast,
        handleBarcodeScan,
        openCheckout,
        closeCheckout
    };
})();
