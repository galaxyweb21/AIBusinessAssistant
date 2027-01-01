(function () {
    'use strict';
    const charts = {};
    let stockCache = [];
    const chatStorageKey = 'ai_chat_history_v2_' + window.DASH_CONFIG.userId + '_' + window.DASH_CONFIG.businessId;
    let chatHistory = [];
    try { chatHistory = JSON.parse(localStorage.getItem(chatStorageKey) || '[]'); } catch (_) { chatHistory = []; }
    let isThinking = false, thinkingElement = null;

    const isDark = document.documentElement.classList.contains('dark-mode');
    const chartText = isDark ? '#94a3b8' : '#64748b';
    const chartGrid = isDark ? 'rgba(148,163,184,0.1)' : 'rgba(148,163,184,0.18)';
    const BRAND = '#4f46e5';

    const CHART_OPTS = {
        responsive: true,
        maintainAspectRatio: false,
        interaction: { mode: 'index', intersect: false },
        plugins: {
            legend: { labels: { color: chartText, font: { size: 11, family: 'Inter' }, boxWidth: 10, usePointStyle: true } },
            tooltip: { padding: 10, cornerRadius: 8, titleFont: { size: 12 }, bodyFont: { size: 12 } }
        },
        scales: {
            x: { ticks: { color: chartText, font: { size: 11 } }, grid: { display: false }, border: { display: false } },
            y: { ticks: { color: chartText, font: { size: 11 } }, grid: { color: chartGrid }, border: { display: false }, beginAtZero: true }
        }
    };

    function renderChart(id, config) {
        const canvas = document.getElementById(id);
        if (!canvas) return;
        if (charts[id]) charts[id].destroy();
        // Chart legends are drawn on a canvas, so translate them here (no-op when the page is in English).
        if (window.uiT && config && config.data && config.data.datasets) {
            config.data.datasets.forEach(function (d) { if (d.label) d.label = window.uiT(d.label); });
        }
        // Month and weekday names on the axes and in tooltips are translated too.
        if (window.uiDate && config && config.data && Array.isArray(config.data.labels)) {
            config.data.labels = config.data.labels.map(function (l) { return window.uiDate(l); });
        }
        charts[id] = new Chart(canvas, config);
    }

    function markFailed(id, why) {
        const el = document.getElementById(id); if (!el) return;
        const note = document.createElement('div');
        note.className = 'db-muted db-load-failed'; note.setAttribute('role', 'alert');
        note.textContent = 'Could not load this (' + why + '). Refresh the page to try again.';
        if (el.tagName === 'CANVAS') { el.style.display = 'none'; el.parentElement.appendChild(note); } else { el.innerHTML = ''; el.appendChild(note); }
    }
    // Fetch JSON; on any failure say so inside the widget instead of leaving it silently empty.
    function loadJson(url, targetId) {
        return fetch(url, { credentials: 'same-origin' })
            .then(r => { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
            .catch(err => { markFailed(targetId, err.message || 'network error'); return null; });
    }

    function money(v) { return 'GH¢' + (Number(v) || 0).toFixed(2); }

    document.addEventListener('DOMContentLoaded', function () {
        fetch('/api/dashboard/', { credentials: 'same-origin' }).then(r => r.ok ? r.json() : null).then(data => {
            if (!data) return;
            const setText = (id, v) => { const el = document.getElementById(id); if (el) el.textContent = v; };
            setText('revenue', money(data.total_revenue)); setText('profit', money(data.total_profit));
            setText('weeklySales', money(data.weekly_sales)); setText('monthlySales', money(data.monthly_sales));
            setText('lowStockCount', data.low_stock_count ?? 0); setText('outOfStockCount', data.out_of_stock_count ?? 0);
        }).catch(() => {});

        loadJson('/api/sales-chart/?period=7days', 'salesChart').then(data => {
            if (data === null) return;
            if (!data) return;
            renderChart('salesChart', { type: 'line', data: { labels: data.labels || [], datasets: [{ label: 'Sales (GH¢)', data: data.data || [], borderColor: BRAND, backgroundColor: 'rgba(79,70,229,0.10)', fill: true, tension: 0.4, borderWidth: 2.5, pointRadius: 0, pointHoverRadius: 5, pointBackgroundColor: BRAND }] }, options: CHART_OPTS });
        }).catch(err => markFailed('salesChart', err.message));

        loadJson('/api/top-products/?period=7days', 'topProductsChart').then(data => {
            if (data === null) return;
            if (!data) return;
            renderChart('topProductsChart', { type: 'bar', data: { labels: data.labels || [], datasets: [{ label: 'Qty Sold', data: data.data || [], backgroundColor: 'rgba(79,70,229,0.85)', borderRadius: 8, maxBarThickness: 36 }] }, options: CHART_OPTS });
        }).catch(err => markFailed('topProductsChart', err.message));

        loadJson('/api/profit-analytics/?period=7days', 'profitChart').then(data => {
            if (data === null) return;
            if (!data) return;
            renderChart('profitChart', { type: 'line', data: { labels: data.labels || [], datasets: [
                { label: 'Revenue', data: data.revenue || [], borderColor: '#2563eb', tension: 0.4, borderWidth: 2.5, pointRadius: 0, pointHoverRadius: 5 },
                { label: 'Cost', data: data.cost || [], borderColor: '#dc2626', tension: 0.4, borderWidth: 2.5, pointRadius: 0, pointHoverRadius: 5 },
                { label: 'Profit', data: data.profit || [], borderColor: '#059669', tension: 0.4, borderWidth: 2.5, pointRadius: 0, pointHoverRadius: 5 }
            ]}, options: CHART_OPTS });
        }).catch(err => markFailed('profitChart', err.message));

        loadJson('/api/ai-insights/', 'insightsList').then(data => {
            if (data === null) return;
            const list = document.getElementById('insightsList');
            if (!list) return;
            const insights = (data && data.insights) || [];
            if (!insights.length) { list.innerHTML = '<div class="db-muted"><i class="fas fa-circle-info" style="margin-right:6px;"></i>No AI insights yet.</div>'; return; }
            list.innerHTML = '';
            insights.forEach(ins => {
                const card = document.createElement('div');
                card.className = 'db-insight ' + (ins.type || 'info');
                card.innerHTML = `<div class="db-insight-icon"><i class="${ins.icon || 'fas fa-lightbulb'}"></i></div><div><div class="db-insight-title">${ins.title || ''}</div><div class="db-insight-message">${ins.message || ''}</div></div>`;
                list.appendChild(card);
            });
        }).catch(() => {});

        loadJson('/api/business-alerts/', 'alertsContainer').then(data => {
            if (data === null) return;
            const container = document.getElementById('alertsContainer'); const countEl = document.getElementById('alertCount');
            if (!container) return;
            const alerts = (data && data.alerts) || [];
            if (countEl) countEl.textContent = alerts.length;
            if (!alerts.length) { container.innerHTML = '<div class="db-muted db-center-empty">No active business alerts.</div>'; return; }
            container.innerHTML = '';
            alerts.forEach(a => {
                const item = document.createElement('div'); item.className = 'db-alert ' + (['success','warning','danger','info'].includes(a.type) ? a.type : 'info');
                const content = document.createElement('div'); const title = document.createElement('div'); title.className = 'db-alert-title'; title.textContent = a.title || 'Business alert';
                const message = document.createElement('div'); message.className = 'db-alert-message'; message.textContent = a.message || ''; content.append(title, message);
                const time = document.createElement('div'); time.className = 'db-alert-time'; time.textContent = a.created_at || ''; item.append(content, time); container.appendChild(item);
            });
        }).catch(() => {});

        loadJson('/api/sales-forecast/', 'forecastText').then(data => {
            if (data === null) return;
            const revEl = document.getElementById('forecastRevenue'), txtEl = document.getElementById('forecastText');
            if (!revEl || !txtEl) return;
            if (!data || !data.forecast_sales) { revEl.textContent = 'GH¢0'; txtEl.textContent = 'No forecast available yet.'; return; }
            const fArr = data.forecast_sales, aArr = data.actual_sales;
            const fVal = fArr.length ? fArr[fArr.length - 1] : 0;
            const aVal = aArr.length ? aArr.reduce((a, b) => a + b, 0) : 0;
            let msg = 'Forecast generated successfully.';
            if (aVal > 0 && fVal > aVal) msg = 'Sales expected to increase';
            else if (aVal > 0 && fVal < aVal) msg = 'Possible sales drop detected';
            revEl.textContent = 'GH¢' + Math.round(fVal); txtEl.textContent = msg;
        }).catch(() => {});

        loadJson('/api/business-risks/', 'riskList').then(data => {
            if (data === null) return;
            const list = document.getElementById('riskList'); if (!list) return;
            const risks = data || [];
            if (!risks.length) { list.innerHTML = '<li style="color:#059669;border:none;"><i class="fas fa-check-circle" style="margin-right:6px;"></i>No major risks detected.</li>'; return; }
            list.innerHTML = '';
            risks.forEach(r => { const li = document.createElement('li'); const icon = document.createElement('i'); icon.className = 'fas fa-exclamation-circle'; icon.setAttribute('aria-hidden', 'true'); icon.style.marginRight = '6px'; li.append(icon, document.createTextNode(String(r))); list.appendChild(li); });
        }).catch(() => {});

        loadChatHistory();
        const chatInput = document.getElementById('chatInput');
        if (chatInput) chatInput.addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); sendMessage(); } });
    });

    let stockType = 'low';
    window.loadStockModal = function (type) {
        stockType = type === 'out' ? 'out' : 'low';
        const el = document.getElementById('stockModal'), body = document.getElementById('stockModalBody');
        if (!el || !body) return;
        document.getElementById('stockModalTitle').textContent = stockType === 'out' ? 'Products out of stock' : 'Products running low';
        document.getElementById('stockSearch').value = '';
        document.getElementById('stockModalSummary').textContent = '';
        body.innerHTML = '<div class="text-center py-4 text-muted"><i class="fas fa-spinner fa-spin"></i> Loading…</div>';
        bootstrap.Modal.getOrCreateInstance(el).show();                 // open at once; the list fills in when it arrives
        fetch('/api/inventory-modal/?type=' + encodeURIComponent(stockType), { credentials: 'same-origin', headers: { 'X-Requested-With': 'XMLHttpRequest' } })
            .then(r => r.ok ? r.json() : Promise.reject(new Error('HTTP ' + r.status)))
            .then(data => { stockCache = Array.isArray(data) ? data : []; renderStockItems(stockCache); })
            .catch(err => {
                stockCache = [];
                body.innerHTML = '';
                const msg = document.createElement('div'); msg.className = 'text-danger py-3 text-center';
                msg.textContent = 'Could not load this list (' + (err && err.message ? err.message : 'network error') + '). Close it and try again.';
                body.appendChild(msg);
            });
    };

    function renderStockItems(items) {
        const body = document.getElementById('stockModalBody'); if (!body) return;
        const summary = document.getElementById('stockModalSummary');
        body.innerHTML = '';
        const total = stockCache.length;
        summary.textContent = total ? (items.length === total ? total + ' product' + (total === 1 ? '' : 's') + (stockType === 'out' ? ' out of stock' : ' running low')
                                                               : items.length + ' of ' + total + ' shown') : '';
        if (!items.length) {
            const empty = document.createElement('p'); empty.className = 'text-muted text-center py-4 mb-0';
            empty.textContent = total ? 'No product matches your search.' : (stockType === 'out' ? 'Nothing is out of stock.' : 'Nothing is running low.');
            body.appendChild(empty); return;
        }
        items.forEach(item => {
            const row = document.createElement('div'); row.className = 'db-stock-modal-row';
            const left = document.createElement('div'); left.style.minWidth = '0';
            const name = document.createElement('span'); name.className = 'db-sm-name'; name.textContent = item.product_name || 'Unnamed product';
            left.appendChild(name);
            if (item.reorder_quantity) {
                const sub = document.createElement('span'); sub.className = 'db-sm-sub'; sub.textContent = 'Usual reorder: ' + item.reorder_quantity;
                left.appendChild(sub);
            }
            const right = document.createElement('div'); right.className = 'db-sm-right';
            const qty = document.createElement('span');
            qty.className = 'db-sm-qty ' + (item.status === 'out' ? 'is-out' : 'is-low');
            qty.textContent = item.status === 'out' ? 'Out of stock' : (item.stock_quantity ?? 0) + ' left';
            right.appendChild(qty);
            if (item.restock_url) {
                const link = document.createElement('a'); link.className = 'db-sm-restock'; link.href = item.restock_url; link.textContent = 'Restock';
                link.setAttribute('aria-label', 'Restock ' + (item.product_name || 'product'));
                right.appendChild(link);
            }
            row.append(left, right); body.appendChild(row);
        });
    }

    window.filterStockItems = function () {
        const q = (document.getElementById('stockSearch').value || '').trim().toLowerCase();
        renderStockItems(q ? stockCache.filter(i => (i.product_name || '').toLowerCase().includes(q)) : stockCache);
    };

    function getCsrfToken() { const el = document.querySelector('[name=csrfmiddlewaretoken]'); return el ? el.value : (document.querySelector('meta[name=csrf-token]')?.content || ''); }
    function persistChatHistory() { try { localStorage.setItem(chatStorageKey, JSON.stringify(chatHistory.slice(-50))); } catch (_) { /* storage may be disabled */ } }

    function formatAIResponse(text) {
        if (!text) return 'No response received.';
        let formatted = String(text).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
            .replace(/^### (.*?)$/gm, '<h4>$1</h4>').replace(/\*\*(.*?)\*\*/g, '<strong>$1</strong>')
            .replace(/\*(.*?)\*/g, '<em>$1</em>').replace(/`([^`]+)`/g, '<code>$1</code>')
            .replace(/^- (.*?)$/gm, '<li>$1</li>').replace(/^\d+\. (.*?)$/gm, '<li>$1</li>')
            .replace(/\n/g, '<br>');
        formatted = formatted.replace(/(<li>.*?<\/li>)/g, m => '<ul style="margin:6px 0 6px 20px;padding:0;">' + m + '</ul>');
        formatted = formatted.replace(/<\/ul>\s*<ul>/g, '');
        return formatted;
    }

    function showThinking() {
        if (isThinking) return; isThinking = true;
        const chatBox = document.getElementById('chatBox'), input = document.getElementById('chatInput'), btn = document.getElementById('sendBtn');
        if (input) input.disabled = true; if (btn) { btn.disabled = true; btn.innerHTML = '<i class="fas fa-spinner fa-spin"></i>'; }
        thinkingElement = document.createElement('div'); thinkingElement.className = 'db-chat-msg ai'; thinkingElement.style.color = '#94a3b8';
        thinkingElement.innerHTML = 'Thinking<span style="display:inline-flex;gap:3px;margin-left:8px;"><span style="width:6px;height:6px;border-radius:50%;background:#4f46e5;animation:onlinePulse 1.4s infinite;"></span><span style="width:6px;height:6px;border-radius:50%;background:#4f46e5;animation:onlinePulse 1.4s infinite;animation-delay:.2s;"></span><span style="width:6px;height:6px;border-radius:50%;background:#4f46e5;animation:onlinePulse 1.4s infinite;animation-delay:.4s;"></span></span>';
        chatBox.appendChild(thinkingElement); chatBox.scrollTop = chatBox.scrollHeight;
    }

    function hideThinking() {
        isThinking = false; if (thinkingElement) { thinkingElement.remove(); thinkingElement = null; }
        const input = document.getElementById('chatInput'), btn = document.getElementById('sendBtn');
        if (input) input.disabled = false; if (btn) { btn.disabled = false; btn.innerHTML = '<i class="fas fa-paper-plane"></i>'; }
    }

    const SOURCE_LABELS = {
        records: ['fa-database', 'From your business records'],
        restricted: ['fa-lock', 'Limited by your role'],
        error: ['fa-triangle-exclamation', 'Could not complete'],
        ai: ['fa-wand-magic-sparkles', 'AI advisor - general guidance, check key figures']
    };

    function addChatMessage(type, text, persist = true, source = '') {
        const chatBox = document.getElementById('chatBox'), div = document.createElement('div');
        div.className = 'db-chat-msg ' + (type === 'user' ? 'user' : 'ai');
        if (type === 'ai') div.innerHTML = formatAIResponse(text); else div.textContent = text;
        if (type === 'ai' && SOURCE_LABELS[source]) {
            const tag = document.createElement('div'); tag.className = 'db-chat-source ' + source;
            const icon = document.createElement('i'); icon.className = 'fas ' + SOURCE_LABELS[source][0]; icon.setAttribute('aria-hidden', 'true');
            tag.appendChild(icon); tag.appendChild(document.createTextNode(' ' + SOURCE_LABELS[source][1]));
            div.appendChild(tag);
        }
        chatBox.appendChild(div); chatBox.scrollTop = chatBox.scrollHeight;
        if (persist) { chatHistory.push({ type, text, source }); chatHistory = chatHistory.slice(-50); persistChatHistory(); }
    }

    window.sendMessage = function () {
        if (isThinking) return;
        const input = document.getElementById('chatInput'); if (!input) return;
        const message = input.value.trim(); if (!message) return;
        addChatMessage('user', message); input.value = ''; showThinking();
        fetch('/api/ai-chat/', { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json', 'X-CSRFToken': getCsrfToken() }, body: JSON.stringify({ message }) })
            .then(async response => { const data = await response.json().catch(() => ({})); if (!response.ok) throw new Error(data.error || data.reply || 'Request failed'); return data; })
            .then(data => { hideThinking(); addChatMessage('ai', data.reply || 'No response received.', true, data.source || 'ai'); })
            .catch(error => { hideThinking(); addChatMessage('ai', error.message || 'Sorry, I encountered an error.'); });
    };

    window.usePrompt = function (prompt) { const input = document.getElementById('chatInput'); if (!input) return; input.value = prompt; input.focus(); window.sendMessage(); };

    // Opened from a page's "Ask about this page" link: ask the ready-made question once, then tidy the address.
    document.addEventListener('DOMContentLoaded', function () {
        const section = document.querySelector('.db-chat[data-ask-prompt]');
        if (!section) return;
        try { history.replaceState(null, '', location.pathname); } catch (_) { /* ignore */ }
        setTimeout(function () { section.scrollIntoView({ behavior: 'smooth', block: 'center' }); window.usePrompt(section.dataset.askPrompt); }, 300);
    });

    function renderHistory(messages) {
        const chatBox = document.getElementById('chatBox'); if (!chatBox) return;
        chatBox.innerHTML = '';
        if (!messages.length) { chatBox.innerHTML = '<div class="db-chat-msg ai"><strong>Welcome!</strong> Ask me about your sales, inventory, profits or business growth.</div>'; return; }
        messages.forEach(msg => addChatMessage(msg.type, msg.text, false, msg.source || ''));
        chatBox.scrollTop = chatBox.scrollHeight;
    }

    function loadChatHistory() {
        const cached = Array.isArray(chatHistory) ? chatHistory : [];
        fetch('/api/ai-chat-history/', { credentials: 'same-origin' })
            .then(response => response.ok ? response.json() : Promise.reject())
            .then(rows => {
                const messages = [];
                (Array.isArray(rows) ? rows.slice().reverse() : []).forEach(row => {
                    if (row.message) messages.push({ type: 'user', text: row.message });
                    if (row.reply) messages.push({ type: 'ai', text: row.reply });
                });
                chatHistory = messages.slice(-50); persistChatHistory(); renderHistory(chatHistory);
            })
            .catch(() => renderHistory(cached));
    }

    window.clearChat = function () {
        if (isThinking) hideThinking();
        if (!window.confirm('Clear your saved assistant conversation?')) return;
        fetch('/api/ai-chat-history/', { method: 'DELETE', credentials: 'same-origin', headers: { 'X-CSRFToken': getCsrfToken() } })
            .then(response => { if (!response.ok) throw new Error('Could not clear chat history.'); chatHistory = []; persistChatHistory(); renderHistory([]); })
            .catch(error => { addChatMessage('ai', error.message || 'Unable to clear chat history.'); });
    };
})();
