# App health report (20 Dec 2026)

## Checked and fine
- **Known vulnerabilities:** `pip-audit` on `requirements.txt` found none.
- **Django:** 5.2.20 is the latest patch of the 5.2 long-term-support line. No need to jump to 6.x.
- **Deploy check:** `manage.py check --deploy` with the production `.env` template: no issues.
- **Python 3.12 (what `runtime.txt` and the Dockerfile use):** fresh virtualenv built only from `requirements.txt` + `requirements-dev.txt`, full suite 221 tests OK. (Day-to-day testing had been on 3.13.)
- **Query counts:** POS grid, categories and the other main lists do not grow per row (Passes 22-24).

## Fixed since this report was written
- Invoice numbers could collide between businesses with the same initials (Pass 32).
- `Inventory.sku` is now unique per business, not across all businesses (Pass 33).
- About 500 lines of unused code removed (Pass 33).
- Expiry and product-insight pages now have tests (Pass 33).

- AI advisor revenue now counts Completed sales only, like every other figure (Pass 35).
- CSV exports are formula-safe and pagination tags/AI sales context are tested (Pass 34).

## Worth doing (not done, needs your call)
2. **`inventory/signals.py` is never registered** (the app config does not import it), so its "recompute purchase totals when a line changes" rule does not run. Purchase totals may be computed elsewhere; wiring it in could double-count, so check before enabling.
3. **Thinly tested areas** (coverage, before Pass 32-33): `sales_context` 18%, `pagination_tags` 27%. The AI answers, expiry and product-insight pages are now covered. These are where a regression would go unnoticed.
4. **Library updates available** (none required): whitenoise 6.9 -> 6.12, psycopg 3.2 -> 3.3, python-dotenv 1.2.2 -> 1.2.4 (minor, low risk); gunicorn 23 -> 27, redis 6 -> 8, groq 0.33 -> 1.x, dj-database-url 2.2 -> 3.x (major, test against real Postgres/Redis first).
5. **Role rules are in logging-only mode by default** (`RBAC_MODE=audit`), so a Cashier can currently open manager-only pages. Denials are now recorded in the Activity log and `python manage.py rbac_report` summarises them; after a normal working week with none that matter, set `RBAC_MODE=enforce` (Pass 35). Note Cashier and Sales cannot use the AI chat once enforced.

## Decision: `inventory/signals.py` stays unregistered

It would recompute a purchase's totals on every `PurchaseItem` save/delete. The purchasing views already call `calculate_totals()` explicitly after their edits, so registering it would add one extra query set per line item and change nothing for normal use. It only matters for edits made outside those views (Django admin). If you edit purchase lines in the admin and see stale totals, register it in `InventoryConfig.ready()` (and add a test); until then it is left alone so nothing existing changes.
