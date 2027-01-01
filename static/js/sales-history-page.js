(function () {
    'use strict';

    const CSRF = (document.querySelector('[name=csrfmiddlewaretoken]') || {}).value || '';

    /* ---------- Live search (client-side, filters current page) ---------- */
    const searchInput = document.getElementById('salesSearch');
    if (searchInput) {
        searchInput.addEventListener('input', function () {
            const q = this.value.toLowerCase().trim();
            document.querySelectorAll('#salesTable tbody .sh-row').forEach(row => {
                row.style.display = (!q || row.innerText.toLowerCase().includes(q)) ? '' : 'none';
            });
        });
    }

    /* ---------- CSV export ---------- */
    window.exportSalesCSV = function () {
        const rows = [];
        document.querySelectorAll('#salesTable tr').forEach(tr => {
            const cells = tr.querySelectorAll('th, td');
            if (!cells.length) return;
            rows.push(
                Array.from(cells).map(c => `"${c.innerText.replace(/"/g, '""')}"`).join(',')
            );
        });
        const blob = new Blob([rows.join('\n')], { type: 'text/csv' });
        const a = document.createElement('a');
        a.href = URL.createObjectURL(blob);
        a.download = 'sales.csv';
        a.click();
    };

    /* ---------- Row click → open details ---------- */
    document.querySelectorAll('.sh-row').forEach(row => {
        row.addEventListener('click', function (e) {
            if (e.target.closest('a, button, .sh-icon-btn')) return;
            openDetails(this.dataset.id);
        });
    });

    /* ---------- Details drawer ---------- */
    let currentSale = null;
    // Bootstrap puts the drawer's dim backdrop in the drawer's own parent. Inside the page layout that backdrop was
    // pushed aside and sat under the top bar, so clicking outside did nothing. Direct child of <body> fixes both.
    (function () {
        const el = document.getElementById('saleDrawer');
        if (el && el.parentElement !== document.body) document.body.appendChild(el);
    })();

    function openDetails(id) {
        const drawerEl = document.getElementById('saleDrawer');
        const body = document.getElementById('saleDrawerBody');

        body.innerHTML = `
            <div class="text-center p-5">
                <div class="spinner-border text-primary" role="status"></div>
                <p style="margin-top:12px;color:var(--text-muted);">Loading…</p>
            </div>
        `;

        const drawer = bootstrap.Offcanvas.getOrCreateInstance(drawerEl);
        drawer.show();

        fetch(`/sales/sale-detail/${id}/`, {
            headers: { 'X-Requested-With': 'XMLHttpRequest' },
            credentials: 'same-origin',
        })
            .then(r => r.ok ? r.json() : Promise.reject())
            .then(data => {
                currentSale = data;
                renderDetails(data);
            })
            .catch(() => {
                body.innerHTML = `<div class="p-4 text-center" style="color:var(--danger);">
                    <i class="fas fa-triangle-exclamation" style="font-size:28px;margin-bottom:10px;display:block;"></i>
                    Failed to load sale details.
                </div>`;
            });
    }

    function renderDetails(data) {
        const body = document.getElementById('saleDrawerBody');

        const statusClass =
            data.status === 'Completed' ? 'completed' :
            data.status === 'Partially Refunded' ? 'partial' :
            data.status === 'Proforma' ? 'proforma' :
            'refunded';

        body.innerHTML = `
            <div class="sd-header">
                <div class="sd-receipt">${data.receipt || data.invoice || '—'}</div>
                <div class="sd-meta">${data.customer || 'Walk-in Customer'} · ${data.date || ''}</div>
                <div class="sd-chip-row">
                    <span class="sd-chip">Total: GH¢${parseFloat(data.total).toFixed(2)}</span>
                    <span class="sd-chip success">Profit: GH¢${parseFloat(data.total_profit).toFixed(2)}</span>
                    <span class="sd-chip ${statusClass === 'refunded' || statusClass === 'partial' ? 'danger' : 'success'}">
                        ${data.status}
                    </span>
                </div>
            </div>

            <div class="sd-tabs">
                <button type="button" class="sd-tab active" data-tab="overview">Overview</button>
                <button type="button" class="sd-tab" data-tab="items">Items (${(data.items || []).length})</button>
                <button type="button" class="sd-tab" data-tab="audit">Audit</button>
            </div>

            <div class="sd-content" id="sdTabContent"></div>
        `;

        // Bind tab buttons
        body.querySelectorAll('.sd-tab').forEach(btn => {
            btn.addEventListener('click', function () {
                body.querySelectorAll('.sd-tab').forEach(b => b.classList.remove('active'));
                this.classList.add('active');
                renderTab(this.dataset.tab);
            });
        });

        renderTab('overview');

        function renderTab(name) {
            const content = document.getElementById('sdTabContent');
            if (name === 'overview') content.innerHTML = buildOverview(data);
            else if (name === 'items') content.innerHTML = buildItems(data);
            else if (name === 'audit') content.innerHTML = buildAudit(data);
        }
    }

    function buildOverview(data) {
        return `
            <div class="sd-info-row"><span class="label">Customer</span><span class="value">${data.customer || '—'}</span></div>
            <div class="sd-info-row"><span class="label">Payment Method</span><span class="value">${data.payment_method || '—'}</span></div>
            <div class="sd-info-row"><span class="label">Subtotal</span><span class="value">GH¢${parseFloat(data.subtotal).toFixed(2)}</span></div>
            <div class="sd-info-row"><span class="label">Tax</span><span class="value">GH¢${parseFloat(data.tax_amount).toFixed(2)}</span></div>
            <div class="sd-info-row"><span class="label">Discount</span><span class="value">− GH¢${parseFloat(data.discount_amount).toFixed(2)}</span></div>
            <div class="sd-info-row"><span class="label">Total</span><span class="value">GH¢${parseFloat(data.total).toFixed(2)}</span></div>
            <div class="sd-info-row"><span class="label">Amount Paid</span><span class="value">GH¢${parseFloat(data.paid).toFixed(2)}</span></div>
            <div class="sd-info-row"><span class="label">Change</span><span class="value">GH¢${parseFloat(data.change).toFixed(2)}</span></div>
            <div class="sd-info-row"><span class="label">Status</span><span class="value">${data.status}</span></div>
            <div class="sd-info-row"><span class="label">Refund Date</span><span class="value">${data.refund_date || '—'}</span></div>

            <div style="margin-top:16px;">
                <a href="/sales/receipt/${data.id}/" target="_blank" class="btn btn-light" style="width:100%;">
                    <i class="fas fa-receipt"></i> Open Receipt
                </a>
            </div>
        `;
    }

    function buildItems(data) {
        const items = data.items || [];
        if (!items.length) {
            return `<div class="sh-empty" style="padding:30px 0;">
                <i class="fas fa-box-open" style="font-size:32px;"></i>
                <p style="margin:0;">No items</p>
            </div>`;
        }
        return items.map(item => `
            <div class="sd-item">
                <div>
                    <div class="sd-item-name">${item.name}</div>
                    <div class="sd-item-meta">
                        Qty: ${item.qty}
                        ${item.refunded_qty > 0 ? ` · Refunded: ${item.refunded_qty}` : ''}
                        · Price: GH¢${parseFloat(item.price).toFixed(2)}
                    </div>
                </div>
                <div class="sd-item-total">GH¢${parseFloat(item.total).toFixed(2)}</div>
            </div>
        `).join('');
    }

    function buildAudit(data) {
        const refunds = data.refunds || [];

        const refundHtml = refunds.length
            ? refunds.map(r => `
                <div class="sd-refund-card">
                    <div class="sd-refund-header">
                        <span>${r.date}</span>
                        <span style="color:var(--text-muted);font-weight:600;font-size:11.5px;">
                            by ${r.processed_by}
                        </span>
                    </div>
                    ${r.reason && r.reason !== '-' ? `<div class="sd-refund-meta">${r.reason}</div>` : ''}
                    ${r.items.map(i => `
                        <div class="sd-refund-item">
                            ${i.name} × ${i.qty} — GH¢${parseFloat(i.total).toFixed(2)}
                        </div>
                    `).join('')}
                </div>
            `).join('')
            : `<div style="padding:20px 0;text-align:center;color:var(--text-muted);font-size:13px;">
                No refunds recorded for this sale.
            </div>`;

        return `
            <div class="sd-info-row"><span class="label">Refund Allowed</span><span class="value">${data.can_refund ? 'Yes' : 'No'}</span></div>
            <div class="sd-info-row"><span class="label">Last Refund</span><span class="value">${data.refund_date || '—'}</span></div>
            <div style="margin-top:16px;">
                <h6 style="font-weight:800;margin-bottom:10px;font-size:13px;">Refund History</h6>
                ${refundHtml}
            </div>
        `;
    }

    /* ---------- Refund flow ---------- */
    document.addEventListener('click', function (e) {
        const btn = e.target.closest('.refund-trigger');
        if (!btn) return;
        e.preventDefault();
        e.stopPropagation();
        openRefund(btn.dataset.id);
    });

    function openRefund(saleId) {
        fetch(`/sales/sale-detail/${saleId}/`, {
            headers: { 'X-Requested-With': 'XMLHttpRequest' },
            credentials: 'same-origin',
        })
            .then(r => r.ok ? r.json() : Promise.reject())
            .then(data => {
                renderRefundModal(data);
                const modal = bootstrap.Modal.getOrCreateInstance(document.getElementById('refundModal'));
                modal.show();
            })
            .catch(() => alert('Failed to load sale data.'));
    }

    const esc = v => String(v == null ? '' : v).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    const money = n => 'GH\u00A2' + (parseFloat(n) || 0).toFixed(2);

    function renderRefundModal(data) {
        const form = document.getElementById('refundForm');
        form.action = `/sales/refund_sale/${data.id}/`;
        const items = data.items || [];
        const refundable = items.filter(i => (parseInt(i.remaining_qty, 10) || 0) > 0);
        const refundedUnits = items.reduce((n, i) => n + (parseInt(i.refunded_qty, 10) || 0), 0);

        document.getElementById('refundSubtitle').textContent = `${data.receipt} \u00B7 ${data.customer}`;
        document.getElementById('refundSaleInfo').innerHTML = `
            <div class="rf-stats">
                <div class="rf-stat"><span>Sale total</span><strong>${money(data.total)}</strong></div>
                <div class="rf-stat"><span>Can still be refunded</span><strong>${refundable.length} ${refundable.length === 1 ? 'item' : 'items'}</strong></div>
                <div class="rf-stat"><span>Already refunded</span><strong>${refundedUnits} ${refundedUnits === 1 ? 'unit' : 'units'}</strong></div>
            </div>`;

        const container = document.getElementById('refundItemList');
        if (!items.length) {
            container.innerHTML = '<div class="rf-empty">This sale has no items.</div>';
            updateRefundTotals();
            return;
        }
        container.innerHTML = items.map(item => {
            const remaining = parseInt(item.remaining_qty, 10) || 0;
            const done = remaining <= 0;
            const name = esc(item.name);
            return `
                <div class="rf-item ${done ? 'is-done' : 'is-on'}" data-price="${esc(item.price)}">
                    <label class="rf-pick">
                        <input type="checkbox" name="items" value="${esc(item.id)}" ${done ? 'disabled' : 'checked'} aria-label="Refund ${name}">
                        <span class="rf-box" aria-hidden="true"><i class="fas fa-check"></i></span>
                    </label>
                    <div class="rf-info">
                        <strong>${name}</strong>
                        <div class="rf-meta">
                            <span>${money(item.price)} each</span>
                            <span>Bought ${esc(item.qty)}</span>
                            ${parseInt(item.refunded_qty, 10) > 0 ? `<span>Refunded ${esc(item.refunded_qty)}</span>` : ''}
                            ${done ? '<span class="rf-tag">Fully refunded</span>' : `<span class="rf-tag ok">${remaining} left</span>`}
                        </div>
                    </div>
                    <div class="rf-side">
                        <div class="rf-stepper" ${done ? 'hidden' : ''}>
                            <button type="button" class="rf-step" data-dir="-1" aria-label="One less ${name}">\u2212</button>
                            <input type="number" name="qty_${esc(item.id)}" class="refund-qty rf-qty" value="${done ? 0 : 1}" min="1" max="${remaining}" inputmode="numeric" aria-label="Quantity of ${name} to refund" ${done ? 'disabled' : ''}>
                            <button type="button" class="rf-step" data-dir="1" aria-label="One more ${name}">+</button>
                        </div>
                        <div class="rf-line">${done ? '' : money(item.price)}</div>
                    </div>
                </div>`;
        }).join('');
        document.getElementById('refundReason').value = '';
        document.querySelectorAll('#refundReasonChips .rf-chip').forEach(c => c.classList.remove('active'));
        updateRefundTotals();
        syncRefundScroll();
    }

    function clampQty(input) {
        const max = parseInt(input.max, 10) || 1;
        let v = parseInt(input.value, 10);
        if (!isFinite(v) || v < 1) v = 1;
        if (v > max) v = max;
        input.value = v;
        return v;
    }

    function updateRefundTotals() {
        const form = document.getElementById('refundForm');
        if (!form) return;
        let units = 0, lines = 0, amount = 0;
        form.querySelectorAll('.rf-item').forEach(row => {
            const box = row.querySelector('input[name="items"]');
            const qtyInput = row.querySelector('.rf-qty');
            const on = !!box && box.checked && !box.disabled;
            row.classList.toggle('is-on', on);
            if (!on || !qtyInput) { const line = row.querySelector('.rf-line'); if (line && !row.classList.contains('is-done')) line.textContent = ''; return; }
            const q = clampQty(qtyInput);
            const price = parseFloat(row.dataset.price) || 0;
            units += q; lines += 1; amount += q * price;
            row.querySelector('.rf-line').textContent = money(q * price);
        });
        document.getElementById('refundCount').textContent = lines
            ? `${units} ${units === 1 ? 'unit' : 'units'} from ${lines} ${lines === 1 ? 'item' : 'items'} (before tax and discount)`
            : 'No items selected';
        document.getElementById('refundAmount').textContent = money(amount);
        document.getElementById('refundConfirm').disabled = !lines;
        const all = document.getElementById('refundToggleAll');
        const boxes = form.querySelectorAll('input[name="items"]:not(:disabled)');
        if (all) { all.hidden = !boxes.length; all.textContent = Array.from(boxes).every(b => b.checked) ? 'Select none' : 'Select all'; }
    }

    /* ---------- Refund window: visible, draggable scroll bar ---------- */
    const rfBody = document.getElementById('refundBody');
    const rfTrack = document.getElementById('refundTrack');
    const rfThumb = document.getElementById('refundThumb');
    const rfMore = document.getElementById('refundMore');
    function syncRefundScroll() {
        if (!rfBody || !rfTrack) return;
        const range = rfBody.scrollHeight - rfBody.clientHeight;
        const overflow = range > 4;
        rfTrack.classList.toggle('on', overflow);
        if (rfMore) rfMore.classList.toggle('on', overflow && rfBody.scrollTop < range - 8);
        if (!overflow) return;
        const trackH = rfTrack.clientHeight;
        const thumbH = Math.max(40, trackH * rfBody.clientHeight / rfBody.scrollHeight);
        rfThumb.style.height = thumbH + 'px';
        rfThumb.style.top = ((trackH - thumbH) * (rfBody.scrollTop / range)) + 'px';
    }
    if (rfBody && rfTrack && rfThumb) {
        rfBody.addEventListener('scroll', syncRefundScroll, { passive: true });
        window.addEventListener('resize', syncRefundScroll);
        const modalEl = document.getElementById('refundModal');
        modalEl.addEventListener('shown.bs.modal', () => { rfBody.scrollTop = 0; syncRefundScroll(); });
        if (window.ResizeObserver) {
            const ro = new ResizeObserver(syncRefundScroll);
            ro.observe(rfBody);
            ['refundItemList', 'refundSaleInfo'].forEach(id => { const el = document.getElementById(id); if (el) ro.observe(el); });
        }
        let drag = null;
        rfThumb.addEventListener('pointerdown', function (e) {
            drag = { y: e.clientY, top: rfBody.scrollTop };
            try { rfThumb.setPointerCapture(e.pointerId); } catch (err) { /* not an active pointer */ }
            rfThumb.classList.add('drag');
            e.preventDefault();
        });
        rfThumb.addEventListener('pointermove', function (e) {
            if (!drag) return;
            const range = rfBody.scrollHeight - rfBody.clientHeight;
            const room = rfTrack.clientHeight - rfThumb.offsetHeight;
            if (room > 0) rfBody.scrollTop = drag.top + (e.clientY - drag.y) * range / room;
        });
        const endDrag = () => { drag = null; rfThumb.classList.remove('drag'); };
        rfThumb.addEventListener('pointerup', endDrag);
        rfThumb.addEventListener('pointercancel', endDrag);
        rfTrack.addEventListener('pointerdown', function (e) {           // tap the bar to jump a page up or down
            if (e.target !== rfTrack) return;
            const r = rfThumb.getBoundingClientRect();
            rfBody.scrollBy({ top: (e.clientY < r.top ? -1 : 1) * rfBody.clientHeight * 0.85, behavior: 'smooth' });
        });
    }

    const refundForm = document.getElementById('refundForm');
    if (refundForm) {
        refundForm.addEventListener('change', function (e) {
            if (e.target.matches('input[name="items"], .rf-qty')) updateRefundTotals();
        });
        refundForm.addEventListener('input', function (e) {
            if (e.target.matches('.rf-qty') && e.target.value !== '') updateRefundTotals();
        });
        refundForm.addEventListener('click', function (e) {
            const step = e.target.closest('.rf-step');
            if (step) {
                const input = step.parentElement.querySelector('.rf-qty');
                input.value = (parseInt(input.value, 10) || 1) + parseInt(step.dataset.dir, 10);
                clampQty(input);
                updateRefundTotals();
                return;
            }
            const chip = e.target.closest('.rf-chip');
            if (chip) {
                const box = document.getElementById('refundReason');
                const on = !chip.classList.contains('active');
                refundForm.querySelectorAll('.rf-chip').forEach(c => c.classList.remove('active'));
                chip.classList.toggle('active', on);
                box.value = on ? chip.textContent.trim() : '';
                return;
            }
            if (e.target.closest('#refundToggleAll')) {
                const boxes = Array.from(refundForm.querySelectorAll('input[name="items"]:not(:disabled)'));
                const target = !boxes.every(b => b.checked);
                boxes.forEach(b => { b.checked = target; });
                updateRefundTotals();
            }
        });
        refundForm.addEventListener('submit', function (e) {
            const anyChecked = refundForm.querySelectorAll('input[name="items"]:checked').length > 0;
            if (!anyChecked) {
                e.preventDefault();
                alert('Select at least one item to refund.');
                return;
            }
            refundForm.querySelectorAll('.rf-qty').forEach(clampQty);
            const btn = document.getElementById('refundConfirm');       // stop a double tap from sending it twice
            if (btn) { btn.disabled = true; btn.innerHTML = '<span class="spinner-border spinner-border-sm" aria-hidden="true"></span> Refunding\u2026'; }
        });
    }
})();
