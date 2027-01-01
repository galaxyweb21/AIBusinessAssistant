document.addEventListener('DOMContentLoaded', function () {

    // --- Submenu toggle with localStorage persistence ---
    const KEY_PREFIX = 'sidebar-submenu:';
    const submenuButtons = document.querySelectorAll('[data-toggle-submenu]');

    submenuButtons.forEach((btn) => {
        const parent = btn.closest('.has-submenu');
        if (!parent) return;

        // derive a stable key from the submenu's first link
        const firstLink = parent.querySelector('.submenu a');
        const key = KEY_PREFIX + (firstLink ? firstLink.getAttribute('href') : Math.random());

        // restore persisted state only if parent wasn't already marked open by server
        if (!parent.classList.contains('menu-open') && localStorage.getItem(key) === '1') {
            parent.classList.add('menu-open');
        }

        btn.addEventListener('click', function (e) {
            e.preventDefault();
            parent.classList.toggle('menu-open');
            if (parent.classList.contains('menu-open')) {
                localStorage.setItem(key, '1');
            } else {
                localStorage.removeItem(key);
            }
        });
    });

    // --- Sidebar search ---
    const search = document.getElementById('sidebarSearch');
    const searchBox = search ? search.closest('.search-box') : null;
    const clearSearch = document.getElementById('sidebarSearchClear');
    const runSidebarSearch = () => {
        if (!search) return;
        const q = search.value.toLocaleLowerCase().trim();
        if (searchBox) searchBox.classList.toggle('has-value', Boolean(q));
        document.querySelectorAll('#sidebarMenu > li').forEach((li) => {
            if (li.classList.contains('modern-header')) return;
            const txt = (li.innerText || '').toLocaleLowerCase();
            const match = !q || txt.includes(q);
            li.style.display = match ? '' : 'none';
            // Reveal matching submenu entries while searching.
            if (q && match && li.classList.contains('has-submenu')) li.classList.add('menu-open');
        });
    };
    if (search) {
        search.addEventListener('input', runSidebarSearch);
        search.addEventListener('keydown', (event) => {
            if (event.key === 'Escape') {
                search.value = '';
                runSidebarSearch();
                search.blur();
            }
        });
        if (clearSearch) clearSearch.addEventListener('click', () => {
            search.value = '';
            runSidebarSearch();
            search.focus();
        });
        // Slash focuses the navigation search unless the user is typing in a field.
        document.addEventListener('keydown', (event) => {
            const target = event.target;
            const typing = target && (target.matches('input, textarea, select, [contenteditable="true"]'));
            if (event.key === '/' && !typing && !event.ctrlKey && !event.metaKey && !event.altKey) {
                event.preventDefault();
                search.focus();
            }
        });
    }

    // --- Mobile close on nav-link click ---
    document.querySelectorAll('#sidebarMenu a.nav-link').forEach((link) => {
        link.addEventListener('click', () => {
            if (window.innerWidth <= 991) {
                document.body.classList.remove('sidebar-open');
            }
        });
    });

    // --- Sidebar toggle button (navbar) ---
    const toggle = document.getElementById('sidebarToggle');
    if (toggle) {
        toggle.addEventListener('click', function () {
            if (window.innerWidth <= 991) {
                document.body.classList.toggle('sidebar-open');
            } else {
                document.body.classList.toggle('sidebar-collapse');
                try { localStorage.setItem('sidebarCollapsed', document.body.classList.contains('sidebar-collapse') ? '1' : '0'); } catch (err) { /* ignore */ }
            }
        });
    }

    // --- Sidebar badge poller ---
    const countsUrl = (window.SIDEBAR_CONFIG || {}).countsUrl;
    if (countsUrl) {
        const refresh = () => {
            fetch(countsUrl, { headers: { 'X-Requested-With': 'XMLHttpRequest' }, credentials: 'same-origin' })
                .then(r => r.ok ? r.json() : null)
                .then(data => {
                    if (!data) return;
                    Object.keys(data).forEach(key => {
                        document.querySelectorAll('[data-badge="' + key + '"]').forEach(el => {
                            el.textContent = data[key];
                        });
                    });
                })
                .catch(() => {});
        };
        // poll every 45 seconds
        setInterval(refresh, 45000);
    }
});
