
## Pass 15 - Supermarket-style sales page

- The cart is now a full-height slide-out drawer (`#cartPanel`, `static/css/pos-supermarket.css`, `static/js/pos-supermarket.js`). It opens from the top-bar cart button or the floating "View cart" bar, and closes with the X, the backdrop or Esc. Checkout (F2 / `#openCheckoutBtn`) is unchanged and closes the drawer first.
- Search and category pills stay pinned under the navbar while scrolling. The product grid uses the full width, with bigger cards, a green price, a round add button and an in-cart quantity badge.
- No cart data or POS internals were changed; the script only moves and observes existing elements. `window.POSCart` exposes open/close/toggle/isOpen.
- Voice: "open the cart", "show the basket", "close the cart".
- Tests: 3 new browser tests plus the updated cart test.

## Pass 16 - "Did you mean...?" for voice

- When a spoken command matches nothing but is close to a page name, the app now asks "Did you mean 'Inventory'?" and opens it on "confirm" (or the button). "Cancel" or any other speech dismisses it. Exact and clear matches behave exactly as before; unrelated phrases still get "Didn't catch a command".
- Tests: node unit test for the near-miss rule and a browser test for the prompt (200 tests total).

## Pass 17 - Ask for a figure by voice

- "How many orders", "what are the sales", "how many customers do we have" read the matching figure card on the current page aloud. If nothing on the page matches, the command falls through to normal handling, so nothing existing is shadowed (till "what is the total", "what is this page" unchanged).
- Tests: node parser test and a browser test.

## Pass 18 - Faster voice turnaround

- Online use always prefers the cloud engine; a single "network" error used to keep the page on the slower on-device/bundled engine until reload. That switch now lasts at most about a minute, after which the app returns to the cloud engine if the internet is back.
- Pause after the app speaks: 700 ms -> 350 ms. Recogniser restart delay: 400 ms -> 150 ms.
- Say "speech mode status" to hear which engine is in use. "Use online speech" pins the cloud engine.

## Pass 19 - Speech flow

- While you speak, the status pill shows what the app is hearing ("go to customers..."), visual only (not announced or spoken).
- A clear page-navigation or read/describe/cart/typebox/speech-mode command that has stopped changing for 450 ms runs immediately, instead of waiting for the speech service's end-of-speech signal. The later final transcript for that phrase is ignored, so nothing runs twice.
- Till commands, form filling, filters, clicks, logout and anything that changes data still wait for the final transcript. The bundled offline engine is unchanged.
- Tests: two browser tests (settled command runs early; unsafe partials never run).

## Pass 20 - Stop the microphone hearing the app

- Bug: with spoken replies on, the app's "Didn't catch a command..." was heard by the microphone as a new command, which produced another "Didn't catch..." and so on forever.
- Fixes: error prompts are never spoken; transcripts (including partial ones) made up mostly of words the app said in the last 20 s are ignored; the pause after speaking is back to 700 ms.

## Pass 21 - Activity log

- New page `/accounts/activity/` (sidebar "Activity log", voice "activity log"): who did what in the business, newest first, with search and an action filter, 50 per page.
- Sign-ins, sign-outs and failed sign-ins are now recorded in the existing audit table (never the password; a failed attempt is attached to the real account when the username exists, so that business sees it). Existing sale/refund/stock entries appear automatically.
- Tenant-isolated: only entries by people who work for the viewer's business. Managers and administrators only, enforced even while `RBAC_MODE=audit`. Platform superusers without a business see everything.
- Login brute-force lockout already existed (`accounts/throttling.py`); unchanged.
- No database migration needed.

## Pass 22 - Sales page speed

- The product grid fetched each card's category with its own query (12 extra queries per page and per "load more"). It now uses `select_related("category")`; product images use `loading="lazy"`.
- Products were already paginated (12 per load) with the existing infinite scroll, so large catalogues were not loaded all at once.
- Test: the query count stays flat as products and categories grow (it fails without the fix: 31 vs 23 queries).

## Pass 23 - List page query audit

- Measured query counts on the inventory, customers, sales history, staff, nicknames and category lists as rows grow. Only the category list grew per row (the `total_products` property counted products for every category). It now reuses the count the view already annotates; the property still works on its own elsewhere.
- Test added: category list query count stays flat.

## Pass 24 - Remaining list pages audited

- Measured query counts with 2 vs 10 rows on suppliers, discounts, taxes, warehouses and transfers: flat, no change needed.
- Purchases, purchase orders, goods receipts, stock history and expiry were read rather than measured (no rows seeded): their querysets already use `select_related` on every relation the pages show.

## Pass 25 - Activity log CSV export

- "Export CSV" button on the activity log downloads up to 10,000 rows using the page's current search and action filter. Same access rules as the page (managers/admins, own business only, enforced regardless of `RBAC_MODE`).
- Cells starting with `=`, `+`, `-`, `@` are prefixed so spreadsheets never run them as formulas (failed sign-ins contain text typed by strangers).
- Each export is itself recorded in the log.

## Pass 26 - Date range for the activity log; more natural till phrasing

- Activity log: From / To date fields (page, paging links and CSV export). Invalid dates are ignored.
- Voice, sales screen: "give me / get me / I want / I need / I'll take / can I have ..." join "add / sell / put"; "another X" and "one more X" add one; "X times three"; several items in one sentence when each starts with a quantity ("give me two soap and three water"). "add salt and pepper" (no quantities) is still one product, and "I want to go to sales" is not treated as a purchase.
- Tests: node parser test and a browser test for multi-item adds.

## Pass 27 - Change a cart quantity by voice

- "make it five" (the last line), "change water to 3", "set quantity of blue soap to ten", "make water five".
- Uses the cart's own + / - buttons one step at a time, so stock limits behave exactly as when clicking ("water is now 20 (that is all the stock there is)"). Zero never deletes: it says to use "remove water". "set payment to cash" and "set discount to 10" are unchanged, and off the sales screen these phrases fall through to form filling.
- Tests: parser cases and a browser test.

## Pass 28 - Voice "undo"

- "undo" / "put it back" presses the cart's existing Undo button after an item was removed (it is only there for a few seconds). With nothing to undo it says so and changes nothing. It never undoes a sale, a payment or a clear-cart confirmation.
- Tests: parser and a browser test (remove, then undo).

## Pass 29 - Everyday wording for page navigation

- Ran ~40 natural requests against the real catalogue. Fixed misses and wrong pages: "sales report" opened the till; "expired products" opened Inventory; "receipts", "print receipt", "what we sold today", "cash register", "move/transfer stock", "create staff", "orders from suppliers", "settings", "what is running out" now reach the right page.
- Regression test runs those phrases against the real catalogue.
- Not covered because no such page exists: "who owes us money" (no outstanding-balance page).

## Pass 30 - Sort any list by voice

- "sort by selling price highest first", "order by name descending", "sort by date newest first", "sort by stock status a to z". Works on the main table of any page; numbers (currency stripped), dates and text are sorted as such. Saying the same sort again without a direction flips it.
- If the wording fits two columns ("price" with both Cost Price and Selling Price) it asks which one and changes nothing. Unknown columns list the real ones.
- It reorders the rows already on screen only (on a paginated list: this page only, and it says so). It never changes data.
- Tests: parser and a browser test on the inventory list.

## Pass 31 - Filter by stock status; app health audit

- "show only low stock", "out of stock", "in stock/healthy" match the coloured status badges in the table rows (Low / Out / Healthy) instead of searching names. "clear filter" now also un-hides rows on pages that have their own search box.
- Health audit written up in `docs/HEALTH_REPORT.md` (dependencies, Python 3.12 verification, unused code, test coverage gaps).

## Pass 32 - AI answer tests, and an invoice-number bug they uncovered

- New tests pin the assistant's database answers (today/yesterday/month sales, counts, low/out of stock, inventory value, best sellers), tenant isolation, "advice" questions going to the advisor, and that a data question never calls the AI provider.
- **Bug fixed:** invoice numbers are `INV-<business initials>-<date>-<seq>` and are unique across all businesses, but the sequence only looked at the *same* business. Two businesses with the same initials (e.g. "Alpha Foods" and "Apex Fabrics" -> `AF`) produced identical numbers, so the second business could not save any sale that day. The next number now looks at every business sharing the prefix, and a clash (two checkouts at once) picks the next free number and retries. Format and per-business numbering are unchanged for ordinary use; explicit invoice numbers are kept.
- Open item (needs a migration, so not done): `Inventory.sku` is unique across all businesses, so one business using SKU "001" blocks every other business from it.

## Pass 33 - SKU per business, unused code removed, expiry and insight tests

- **SKU:** unique per business instead of across all businesses (migration `inventory/0003_sku_unique_per_business`; safe on existing data because global uniqueness already implies per-business uniqueness; products with no SKU are not compared). The product form shows a friendly "Another product in your business already uses this SKU" instead of a database error.
- **Unused code removed** (nothing imported it; verified by search and by importing every remaining module): `business/ai.py`, `business/utils.py`, `dashboard/serializers.py`, `inventory/services.py`, `dashboard/services/{action_engine,ai_engine,business_metrics,general_business_ai,insight_engine}.py`.
- **Tests:** expiry bands, dashboard counts and value at risk, tab/search filters, CSV export, adding batches (with/without adding to stock), disposal (stock, history, audit, drifted batches never push stock negative, over-disposal refused), tenant isolation; product insight (velocity forecast, refunds and the 30/90-day windows, other business's sales ignored, alerts). Checked by deliberately breaking the code: the tests fail.

## Pass 34 - CSV safety everywhere; tests for pagination and the AI sales context

- Shared helper `accounts/csv_utils.py` (`safe_cell`, `safe_row`): text starting with `= + - @` (or tab/CR) gets a leading apostrophe so Excel/Sheets never run it as a formula. Numbers (including negatives), "-" placeholders and ordinary text are untouched. Now used by the activity-log, stock-history and expiry exports (product, supplier and batch names are typed by staff).
- Tests: the helper, both new exports, the pagination tags (filters kept, page window with ellipses), and the AI sales context (empty business, totals, trend up/down, top product, tenant isolation).
- Noted, not changed: the AI advisor's sales context sums sales of every status (pending and refunded included), whereas the assistant's direct answers count Completed only, so the two can show different revenue. Changing it alters what the advisor is told, so decide first which is intended.

## Pass 35 - One revenue rule; role rules ready to enforce

- **Revenue:** the AI advisor's sales context now counts Completed sales only (pending, pro forma and refunded sales no longer inflate revenue or the top-product ranking), the same rule the assistant's direct answers, alerts and forecasts use.
- **Role rules:** every access the policy would deny (`RBAC_MODE=audit`) or does deny (`enforce`) is now written to the activity log as "Access Would Be Denied" / "Access Denied" (once per person and page per 10 minutes), so managers can review it on the Activity log page. New command `python manage.py rbac_report [--days 30]` lists the pages each role cannot open and summarises recorded denials.
- To switch on enforcement: run in audit mode for a normal working week, run `rbac_report`, fix any line where someone legitimate was flagged (right role or policy change), then set `RBAC_MODE=enforce`. Until then a Cashier can open manager-only pages, including adding staff accounts.
- Tests: denial logging (audit lets through and logs once; enforce blocks and logs; allowed pages log nothing; managers see entries), the report command, and the completed-only revenue rule.

## Pass 36 - AI chat: access rule and wider built-in answers

**Access rule.** The chat is now open to every role (`ai-chat`, `ai-chat-history`), but what it will say depends on the role:

| Topic | Admin / Branch Manager | Sales / Cashier |
|---|---|---|
| Stock, low stock, products, customers, expiry, taxes, discounts, warehouses/transfers, purchase-order *counts*, how-to help | yes | yes |
| Sales totals, profit, refunds, payment methods, top customers, inventory value, suppliers and amounts owed, purchase-order lists, staff, stock movements, activity, daily summary | yes | refused with a short explanation |

A non-manager's money question never reaches the AI provider and no business context is sent for it. `ai-insights`, `profit-analytics` and `mark_ai_read` stay manager-only.

**Wider answers before the AI provider.** New `dashboard/services/ai/direct_answers.py` answers from the business's own records (always scoped to the business): how-to guidance for ~20 tasks, profit, refunds, payment methods, top customers, customers, suppliers, what is owed, purchase orders, recent purchases, expiry, staff, warehouses, taxes and discounts, stock movements, activity and a "today at a glance" summary; sales gained "last week" and "last month". Advice questions ("how can I increase sales") still go to the provider. Sales/profit figures count Completed sales only.

Tests: `tests/test_ai_coverage.py` (17). Full suite 288 tests OK on Python 3.13 and 3.12; ruff clean; no model changes. Not tested here: real Groq calls.

### Pass 36 addendum - chat panel visible to every role

The dashboard used to hide the whole AI chat panel from anyone without profit access, so Sales/Cashier users could not reach the chat the new rule opened to them. The panel now shows for every role (`can.ai_chat`). Suggestion chips are role-aware: everyone gets Low stock, Expiring soon and How to sell; managers also get Today's sales, Best sellers and Cash flow advice. Tests: `test_role_ui` (cashier sees chat, no money chips). Suite: 289 tests OK on Python 3.13 and 3.12.

## Pass 37 - Dashboard chat shows where each answer came from

`/api/ai-chat/` now returns `{"reply": ..., "source": ...}` and the dashboard puts a small label under every assistant message:

| source | label | meaning |
|---|---|---|
| `records` | From your business records | built-in answer computed from this business's data (no AI provider) |
| `restricted` | Limited by your role | a manager-only topic asked by Sales/Cashier |
| `error` | Could not complete | records lookup failed |
| `ai` | AI advisor - general guidance, check key figures | answered by the AI provider |

The label is kept with the browser's saved chat; messages reloaded from the server history (older ones) show no label. `reply` is unchanged, so existing clients keep working. Tests: `test_ai_coverage.ReplySourceTests`, `test_browser.test_chat_labels_where_each_answer_came_from`. Suite: 291 OK on Python 3.13 and 3.12.

## Pass 38 - "Ask about this page" shortcuts

List pages (Inventory, Sales history, Point of sale, Customers, Expiry, Suppliers, Purchases, Purchase orders, Transfers) show a small **Ask about this page** button at the bottom-right. It lists a few ready-made questions; choosing one opens the dashboard chat and asks it immediately (the answer carries the Pass 37 source label), then tidies the address bar.

- Code: `dashboard/ask_ai.py` (question catalogue, per-page lists, context processor), `templates/partials/_ask_ai.html`, `static/css/ask-ai.css`, `?ask=` handling in `dashboard.views.index`.
- Safety: the link carries a short key, never free text; unknown or empty keys are ignored. Money/supplier questions are offered, and honoured through the link, for managers only.
- Every offered question is tested to be answered from the records, so none of them can fall through to the AI provider. Pure CSS/`<details>`, no inline script (CSP-safe), hidden when printing.
- To add a question: add it to `PROMPTS`, then to a page in `PAGE_ASKS`; the test fails if a question is not answerable from the records.

Tests: `test_ask_ai.py` (9), `test_browser.test_ask_about_this_page_opens_the_chat_and_asks`. Suite: 301 OK on Python 3.13 and 3.12; ruff clean; no model changes.

## Pass 39 - Chat follow-ups ("and last month?")

A short message that only changes the time period is now joined to the user's previous question: after "what is my profit today", "and last month?", "what about yesterday" or just "this week" is answered as "what is my profit last month". The reply starts with `Taking that as: <full question>` so the person can see what was understood.

- Code: `dashboard/services/ai/followup.py` (`is_followup`, `rewrite`, `resolve_followup`), wired at the top of `analyze_with_ai`.
- Scope: period words only (today, yesterday, this/last week, this/last month, this year, all time). Messages longer than 6 words, or that say anything else, are never treated as follow-ups. Topic follow-ups ("and refunds?") are not covered yet.
- Continues from the most recent earlier message of the same user in the same business that is not itself a follow-up, so "and last month?" then "what about this year?" both continue the original question. The history stores exactly what the user typed.
- Role limits still apply: a follow-up is answered under the asking user's role, so a Cashier gets the same refusal as for the full question.

Tests: `test_ai_followup.py` (6). Suite: 307 OK on Python 3.13 and 3.12; ruff clean; no model changes.

## Pass 40 - Topic follow-ups and a phone-friendly sales screens

**Topic follow-ups.** After a question, "and refunds?", "what about profit this week", "and suppliers?" or "and top customers" now continue the conversation. Topic follow-ups need a lead-in ("and", "what about", "how about", "same for"), so a plain "refunds" is still an ordinary question. The period is carried over only where it matters (sales, profit, refunds, payment methods), and chains work: sales last month -> "and refunds?" -> "what about this week" answers refunds this week. Each reply still starts with `Taking that as: ...`. Code: `dashboard/services/ai/followup.py`. Tests: `test_ai_followup.py` (8).

**Phone layout.**
- *Sales History:* the 900px-wide table (amount, status and actions were off-screen) becomes one card per sale: receipt + status, customer + amount/profit, date + action buttons (44px touch targets). The three summary cards sit in one compact row. The filter tabs are one swipeable row instead of a wrapped block. Header buttons share one row. Desktop is unchanged.
- *Point of sale:* the four figures form a 2 x 2 grid instead of a strip running off the screen; product cards have a smaller picture, clamped title and category, and a price that cannot be overlapped by the add button.
- *Ask-about-this-page* button is a round icon on phones and lifts above the "View cart" bar.
- Checked at 320, 360, 375, 414, 768 and 1366px: no sideways scrolling. Test: `test_browser.test_sales_pages_fit_a_phone_screen`.

Suite: 310 OK on Python 3.13 and 3.12; ruff clean; no model changes.

## Pass 41 - Phone-friendly list pages, filters and search; Purchase Orders crash fixed

**Bug fixed.** The Purchase Orders list (and a purchase order's detail page) crashed with a server error as soon as any order was in a receivable state: the "Receive" button used the URL name `create_goods_receipt`, which takes no order id. It now uses `receive_purchase_order`. Regression test: `test_ask_ai.PurchaseOrderPagesRenderTests`.

**Cards on phones (<= 768px).** One reusable pattern: add `mobile-cards` to a list table and, on phones, every row becomes a card with the column headings as labels (`static/css/mobile-cards.css`, `static/js/table-cards.js`). Applied to Customers, Inventory, Suppliers, Purchases, Purchase orders, Goods receipts, Transfers, Warehouses, Taxes, Discounts, Staff and Supplier payment history. Desktop and tablet keep the normal table. The coloured figure cards on these pages (`kpi-row`) sit two across.

**Filters.** The Sales History status tabs and the Point of sale category pills are swipeable rows (`data-scroll-chips`, `static/js/scroll-chips.js`): the chosen chip is scrolled into view and the edge with more chips fades.

**Search.** Sales History's search was a box inside a box (the field painted a lighter second box, obvious in dark mode). It is now one box with a 16px field, search keyboard key and accessible label.

**Ask-about-this-page** is a small round icon on the bottom edge on phones, no longer over the cards.

Tests: `test_browser` phone tests (sales pages fit, list pages become cards and stay tables on desktop, filter row keeps the chosen tab in view, one-box search). Suite: 313 OK on Python 3.13 and 3.12; ruff clean; no model changes.

## Pass 42 - Phone-friendly forms and cart

- **Add / edit product:** price and stock fields sit two across; the *Create Product* button now comes last (after Image and Options) instead of in the middle; the Featured / Track Stock options were stretched into wide empty boxes by the global input styling and are now normal checkboxes (also fixed on desktop).
- **New purchase / New purchase order:** the line-item table that ran off the screen (quantity, discount, tax hidden) becomes one labelled card per line on phones, with the remove button at the bottom; added lines get their labels automatically.
- **Point of sale cart drawer:** the Checkout button is no longer covered by the floating voice buttons, and the Ask icon hides while the cart is open.
- Checked: staff registration, business profile, supplier form and the checkout/payment panel already fit a phone and needed no change.

Tests: `test_browser.test_forms_and_cart_are_usable_on_a_phone`. Suite: 314 OK on Python 3.13 and 3.12; ruff clean; no model changes.

## Pass 43 - Phone pass over the remaining pages

Every page that opens without an id was loaded at phone width and measured for sideways overflow; the ones that needed work were fixed.

- **Dashboard:** the four figure cards are a compact 2 x 2 grid (were four tall cards).
- **Expiry, Inventory history, Activity log:** tables become labelled cards; the tab rows are swipeable instead of wrapping.
- **Categories:** figure cards two across; the All/Active/Inactive filter is one swipeable row.
- **Bug fixed:** `/accounts/index/` (an old address of the dashboard) returned a server error because its template no longer exists; it now redirects to the dashboard. Test: `test_ask_ai.OldDashboardAddressTests`.
- Fixed in passing: a card-layout rule treated a column called "Action" (Activity log) as a row of buttons and hid its label.
- Already fine, no change: Business profile, Staff, Suppliers, Warehouses, Transfers, Taxes, Discounts, Labels, Templates, Product aliases, the AI/analytics screens.

Tests: `test_browser.test_every_main_page_fits_a_phone_screen` (23 pages, no sideways scrolling at 360px) and `test_activity_log_rows_are_labelled_cards_on_a_phone`. Suite: 317 OK on Python 3.13 and 3.12; ruff clean; no model changes.

## Pass 44 - Phone pass over pages for a specific record

One record of each kind was created (sale, customer, supplier, purchase, purchase order, goods receipt, transfer, product, staff, tax, discount, warehouse) and every safe read-only record page was opened at phone width and measured.

- **Receipt:** the line-total column was cut off; all four columns now fit (screen only, printing untouched).
- **Purchase, purchase order, goods receipt, supplier, transfer, customer purchases, product intelligence:** line-item and history tables become labelled cards.
- **Receive goods / goods receipt form:** the quantity, unit cost and expiry inputs were partly off-screen; each line is now a card with all inputs visible.
- **Label select, transfer create, product nicknames, backup list, label templates:** same card layout.
- Already fine: sale edit, refund, customer/supplier/tax/discount/product/warehouse/staff edit forms, restock, damaged stock, supplier payment, product warehouse stock.

Tests: `test_browser.test_record_pages_fit_a_phone_screen` (13 record pages + receipt columns + receiving inputs). Suite: 318 OK on Python 3.13 and 3.12; ruff clean; no model changes.
Not covered: pages that change data on GET or need a POST first (delete, dispatch, post, dispose) were deliberately not opened.

## Pass 45 - Voice responsiveness and a dark-mode pass

**Voice: why a new command felt slow after a reply.** Three real causes, each reproduced by a test that fails without its fix:
1. *A swallowed command.* A command that ran early from a settled partial left a marker; when the engine restarted (it numbers results from 0 again) the next command's final result matched the marker and was silently dropped, so you had to say it twice. The marker now expires after 6 s and is cleared whenever a listening session starts.
2. *Deaf while speaking, then a long silence.* While the app speaks, everything is ignored (it could be its own voice), and a 0.7 s quiet moment followed. Now "stop reading" / "stop speaking" / "hush" / "enough" is always heard, and the quiet moment is 0.35 s.
3. *Stuck deaf.* If the browser never reports that speech finished (a known quirk with long text or background tabs) the app stayed deaf. "Speaking" now expires after the time the text should take.

Honest limit: the delay between you finishing a phrase and the cloud speech service returning its final text is outside the app. Clear navigation commands already run early from the settled partial (about 0.45 s); commands that change data (adding to the till, filling forms) still wait for the final text on purpose.

**Dark mode.** Every page (53) was loaded in dark mode and measured for unreadable text and light-coloured panels. Fixed in `static/css/dark-fixes.css`: info/success/warning/danger alerts (near-white text on a pale box), sidebar section headings (too dim), white text on yellow badges (also in light mode), white table-header bands. The crawl now reports no low-contrast text and no light panels, at desktop and phone width. The change-password page is intentionally dark-only (like the sign-in pages). Test: `test_browser.test_dark_mode_text_stays_readable`.

Tests: 3 voice browser tests + 1 dark-mode test. Suite: 322 OK on Python 3.13 and 3.12; ruff clean; no model changes.

## Pass 46 - Faster microphone restart after a page change

After every voice navigation the page reloads and voice control restarts. Each restart ran an asynchronous "is on-device speech available?" browser check before the microphone opened, which added a noticeable pause (up to a second or more on some machines) before the next command could be heard.

- The app now remembers that the last start used cloud speech and, while you are online and have not chosen on-device speech, opens the microphone immediately. Going offline, choosing on-device speech, or a speech-service error all bypass this shortcut, so offline behaviour is unchanged.
- The pause before the speech engine restarts itself after it ends dropped from 150 ms to 60 ms.
- Test: `test_microphone_restarts_at_once_after_a_voice_navigation` (fails if the shortcut is removed). Suite: 323 OK on Python 3.13 and 3.12; ruff clean; no model changes.

Still outside the app's control: the cloud speech service's own end-of-speech delay.

## Pass 47 - Till voice commands run from the settled partial (safely)

Till commands used to wait for the speech service's final text, which is the slowest part of the chain. A small, deliberately narrow set now runs as soon as the live transcript stops changing:

- **Payment method, exact amount, undo** - complete phrases that cannot turn into a different command; after 0.45 s of a steady transcript.
- **"add <product>"** - only when the words match exactly one product name or nickname *and no other product name starts with them* (so "add cola" keeps waiting when "Cola Zero" exists); after 0.8 s. The final result is then ignored so nothing is added twice.

Everything else stays on the final text: quantities, several items, removing, changing a quantity, discounts/taxes, customers, completing a sale, clear cart, form filling. Anything wrongly added can be reversed with "undo".

Tests: `test_exact_product_name_adds_early_but_a_name_that_could_grow_waits` (fails if early adding is switched off); the existing "partial speech never fills forms or runs till commands" test still passes. Suite: 324 OK on Python 3.13 and 3.12; ruff clean; no model changes.

## Pass 48 - Till integrity audit (sales and refunds)

A read-only audit of sale completion and refunds found five problems, all fixed without changing normal behaviour:

1. **Half-done refunds.** When a later line had an invalid quantity the refund view returned an error but did not roll back, so the refund record and the stock restored for earlier lines stayed saved. It now rolls everything back.
2. **Pro-forma invoices could be refunded** (they passed the 24-hour rule), which added stock that was never taken. `Sale.can_refund` now requires a Completed or Partially Refunded sale (the Refund button disappears for pro-formas).
3. **Concurrent refunds** of the same item could both pass the quantity check. The sale, its lines and the product rows are now locked for the duration of the refund.
4. **Replayed sales.** Back-button resubmits or network retries could create a second sale. The checkout form now carries a one-time token (`pos_token`); a repeat is refused with "already processed" (checked up front and again by a unique database column, `Sale.idempotency_key`, so two simultaneous requests also make only one sale). A failed sale does not use up its token; posts without a token behave as before. New migration `sales/0002_sale_idempotency_key` (nullable column, safe to apply).
5. **Silent failures.** An unexpected error while completing a sale showed a message but left no trace; it is now logged with the traceback.

Not changed, noted for a decision: `update_sales` lets tax/discount/payment method be edited after the fact without recomputing the totals; a Completed sale can be saved with an amount paid below the total (may be intentional for credit sales); a cart line whose product id is invalid is skipped silently.

Tests: `test_till_integrity.py` (9; each fix fails its test when removed). Suite: 333 OK on Python 3.13 and 3.12; ruff clean; migrations consistent.

## Pass 49 - Two-factor sign-in (authenticator app)

Optional for every user by default; nothing changes for anyone who does not turn it on, and existing sessions are not interrupted.

- **Standard TOTP** (RFC 6238; verified against the RFC's test vectors) - works with Google Authenticator, Microsoft Authenticator, Authy, 1Password. Written with the standard library; `segno` draws the QR code (optional - without it the setup key is shown), `cryptography` encrypts the stored secret (already installed by xhtml2pdf; now listed in requirements.txt).
- **Where:** user menu -> *Two-factor sign-in* (`/accounts/two-factor/`). Scan the code, enter the 6-digit code, and 8 single-use recovery codes are shown once (stored only as hashes).
- **Sign-in:** after the password, a second page asks for the code (or a recovery code). Until then the whole app (pages and API, including `/admin/`) is closed, apart from the check page, log out, static files and `/healthz`. The user returns to the page they wanted; an off-site `next` is ignored.
- **Safety:** a code works once (replay refused) and only within one 30-second step of drift; 5 wrong codes lock that user for 10 minutes (even a right code is refused, mirroring the password throttle); turning it off or making new recovery codes needs the password / a current code; all events are in the activity log (`2FA Enabled`, `2FA Failed`, `2FA Recovery Code Used`, `2FA Disabled`, ...).
- **Requiring it:** set `TWO_FACTOR_REQUIRED_ROLES="Admin,Branch Manager"` (empty by default). Those roles are sent to the setup page at their next sign-in and cannot turn it off. Suggested rollout: let managers enrol voluntarily for a week, then set the variable.
- **Lost phone, no recovery codes:** `python manage.py reset_2fa <username>` (or delete their entry under Accounts -> Two factors in `/admin/`); they then sign in with the password and enrol again.
- **Notes:** the secret is encrypted with a key derived from `SECRET_KEY`, so rotating `SECRET_KEY` means users must re-enrol (run `reset_2fa` for them). Sessions that were already open when someone enrols stay open until they expire - use *Log out* on other devices if needed. New migration `accounts/0003_twofactor`. `TWO_FACTOR_MAX_FAILURES` / `TWO_FACTOR_LOCK_SECONDS` tune the lockout.

Tests: `test_two_factor.py` (18, each safety rule fails its test when removed) + a browser test that the pages render under the enforced CSP and fit a phone. Suite: 352 OK on Python 3.13 and 3.12; ruff clean; migrations consistent.

## Pass 50 - Audit-trail completeness

A scan of every state-changing view against the activity log found these gaps, now closed:

- **Newly recorded:** supplier create/update/delete; warehouse create/edit/delete; per-warehouse stock re-splits (old -> new per warehouse); stock transfers (created with units, dispatched, received, cancelled); category create/update/delete; product nicknames added/removed.
- **Before and after values:** staff updates now say `Changed: role Cashier -> Branch Manager; email ...` (never passwords); tax and discount updates say `10% -> 15%` (the discount update recorded no rate at all); supplier and category updates list the changed fields.
- **A hole in the log itself:** `StaffProfile` carried a `GenericRelation` to `AuditLog`, so deleting a staff member silently deleted every log entry about them. Removed (no database change).
- **Append-only:** entries can no longer be edited or deleted through the app's code (`save` on an existing entry, `delete`, and queryset `update`/`delete` raise `PermissionError`). Deleting a user still keeps their entries (the user link just becomes empty). The test that back-dated a row now does so through the base queryset.
- New helper `accounts/audit.py` (`record(request, action, description, obj)`) for consistent entries.

Limits worth knowing: this protects against mistakes and ordinary code, not against someone with direct database access or a superuser shell. For that, give the application's database user no UPDATE/DELETE permission on `accounts_auditlog` (or add a trigger), and ship the log to an external store. Not logged on purpose: viewing pages, label-template edits, marking AI insights read, the first-time business registration.

Tests: `test_audit_trail.py` (9). Suite: 361 OK on Python 3.13 and 3.12; ruff clean; no migrations.

## Pass 51 - Dashboard charts and analysis: one rule for "a sale that counts"

Reported: a sale completed today did not show on the dashboard charts. The sales chart, top products and profit chart all drew correctly for a fresh Completed sale in a real browser, so the cause was in how *other* sales were treated. Cross-checking every chart, tile, insight, forecast, alert and AI figure against the till and Sales History found three disagreements, now fixed with one shared rule (`dashboard/sales_scope.py`):

1. **Partly refunded sales vanished.** The till and Sales History count Completed *and* Partially Refunded sales; every chart, KPI tile, AI figure, forecast and alert counted only Completed. Refund one item of a sale and the whole sale dropped out of the numbers. They now count what remains (a refund already lowers the sale total; line-level figures use the remaining quantity / total / profit).
2. **The profit chart had no status filter.** It counted Pro-forma invoices (nothing sold) and fully Refunded sales as revenue and profit. It now uses the same rule as the sales chart.
3. **Days were UTC days.** "Today" and each sale's day were taken in UTC while the filters used the business time zone, so in any deployment with a time zone other than UTC+0 a sale made near midnight landed on the wrong bar or none. Charts, forecasts, the POS "today" tiles, inventory, expiry and purchasing "today" figures now use the business's local day. (No change for `Africa/Accra`, which is UTC+0.)

If today's sale is still missing after upgrading, check on the Sales History page that it shows as Completed or Partially Refunded (a Pro-forma is deliberately not revenue) and that you are signed in to the same business.

Tests: `test_dashboard_numbers.py` (5: fresh sale in every chart and tile, partial refund, full refund, pro-forma, time zone UTC+13) and a browser test that the three dashboard charts draw today's sale; each fails against the old rule. Suite: 367 OK on Python 3.13 and 3.12; ruff clean; no migrations.

## Pass 52 - Dashboard widgets that were silently blank

Reported again after Pass 51: Sales Trend, Top Products, AI Insights, Profit Analytics and the other widgets stayed empty while the KPI cards and the AI chat worked.

What the working and failing parts do differently: the KPI cards filter sales with a plain time comparison (`created_at >= ...`); every failing widget (and the forecast and the "this week / this month" AI figures) used Django's `created_at__date` lookup. That lookup cannot use an index and, on databases without time-zone support (MySQL without its time-zone tables loaded is the classic case), silently matches *nothing* - no error, just empty charts - while simple totals still work. It is also how a database can quietly disagree with a SQLite test run.

- All dashboard, forecast, AI-context, POS "today" and inventory-intelligence queries now use explicit aware date-time ranges for the business's local day (`dashboard/sales_scope.day_window/day_start`), which behave identically on PostgreSQL, MySQL and SQLite and can use an index. (History pages that filter by a typed date keep `__date`.)
- **No more silent blanks.** If a dashboard widget cannot load (server error, network, permission), it now says so inside the card - "Could not load this (HTTP 500). Refresh the page to try again." - instead of staying empty. If a widget still shows that message, the status code in it tells us exactly what failed (500 = server error: check the server log for the traceback; 403 = permission; 0/network = connection or proxy).
- Tests: a guard that the chart SQL never uses a date cast (fails if the old lookup returns), a browser test that failing widgets show the message while the rest still draw, plus the Pass 51 number tests. Suite: 369 OK on Python 3.13 and 3.12; ruff clean; no migrations.

## Pass 53 - Business Alerts widget no longer fails with a server error

After Pass 52 every dashboard widget loaded except Business Alerts, which showed "Could not load this (HTTP 500)" (the visible error message added in Pass 52 is what pinpointed it).

It is the only widget that **writes** to the database on every page load (delete the old alerts, create new ones one row at a time), so any database-side problem - a lock or deadlock, a missing column or table, a permission, a character-set limit - became a 500. It passes on SQLite, so the exact database error could not be reproduced here; the endpoint is now built so that none of those can break it:

- `compute_alerts()` works the alerts out with reads only.
- `generate_business_alerts()` saves them in one step (`bulk_create` inside a savepoint, so a failure cannot poison a caller's transaction) and, on any error, **logs the full traceback** ("Business alerts could not be saved ...") and returns False instead of raising. The other pages that refresh alerts after product, expiry and purchasing changes are protected the same way.
- The API shows the saved alerts when saving worked, otherwise the freshly computed ones, and an empty list only if even that fails - never an error page.

**To find the underlying database problem:** look in the server log for `Business alerts could not be saved`; the traceback under it names it. A common cause is a pending migration: run `python manage.py migrate` (the table is `dashboard_businessalert`) and check `python manage.py showmigrations dashboard`.

Tests: 4 new (normal and no duplicates on reload, failing save still shows alerts, total failure gives an empty list, refresh callers survive a failure). Suite: 373 OK on Python 3.13 and 3.12; ruff clean; no migrations.

## Pass 54 - Session hardening

- **Idle sign-out.** After `SESSION_IDLE_TIMEOUT_MINUTES` without activity (default **120**; `0` turns it off; fractions allowed) the next request signs the person out: pages go to the sign-in page and come back to where they were, API calls get a 401 with a login link. Each timeout is in the activity log (`Session Timed Out`). Sessions that were open before the upgrade are not kicked out.
- **A busy till is not idle.** The browser (`static/js/session-guard.js`) counts clicks, typing, touch, scrolling and *voice commands* as activity and pings `/accounts/keepalive/` while someone is working without loading pages. Two minutes before the sign-out a "Still there? You will be signed out in 1:59" dialog appears; **Stay signed in** renews the session. Activity in another tab of the app counts too. If the server reports the session is gone, the browser goes to the sign-in page instead of showing errors.
- **Sign out of all devices** (user menu, `POST /accounts/sessions/end-all/`): ends every live session of that user, this one included, and logs it (`Signed Out Everywhere`). Useful after a lost phone or a shared computer.
- **Deactivating a staff member** now ends their open sessions immediately (before, an already-open session kept working). Deleted users were already signed out.
- **Passwords:** minimum length is now **10** (`PASSWORD_MIN_LENGTH`), on top of the existing common-password, numeric-only and similar-to-username checks. Length plus the common-password list is what current guidance (NIST 800-63B) recommends rather than forced symbols. Existing passwords keep working; the rule applies when one is set or changed.
- Unchanged: the 14-day absolute cookie lifetime (`SESSION_COOKIE_AGE`); consider shortening it (for example 86400 = 1 day) for shared devices.

Tests: `test_sessions.py` (12) and three browser tests (warning appears and Stay works; activity keeps the warning away; doing nothing signs out). Suite: 388 OK on Python 3.13 and 3.12; ruff clean; no migrations.

## Pass 55 - Stock take (physical count and adjustment)

New page **Inventory -> Stock Take** (`/inventory/stock-takes/`, management roles only; voice: "stock take").

1. **Start** a count for all stock-tracked products or one category. The system's stock is noted per product at that moment.
2. **Count**: enter what you find on the shelves. Leave a box empty to skip a product. Type or **scan a barcode** into the search box and press Enter to jump to that product; Enter in a box moves to the next. The difference shows live (+2 / -3), progress is saved with *Save progress*, and a phone layout keeps the buttons in reach.
3. **Review** lists only the differences, with units and value (at cost) short and over, and the products left uncounted. Nothing has changed yet.
4. **Apply** adjusts stock, writes one stock-history entry per product (type *Manual Adjustment*, reference = the stock-take number, with "counted X, system expected Y") and one activity-log entry with the net value and the largest differences. A completed count is read-only and can be exported as a CSV (formula-safe).

Safeguards: only the *difference* is applied (counted - expected) to the stock *now*, so sales made while people count are not undone (expected 10, 3 sold, shelf shows 8 -> stock 7 becomes 5, not 8); stock never goes below 0; products are row-locked and the count is closed in one transaction so a double click or two managers cannot apply it twice; cancelling changes nothing; each business sees only its own counts. Not adjusted: expiry batches and the per-warehouse split (the same as the existing "mark damaged" action) - after a count, re-split warehouse stock on the product's warehouse page if you use warehouses.

New migration `inventory/0004_stock_take` (two new tables, no change to existing data). Tests: `test_stocktake.py` (17; the sales-during-count, below-zero and double-apply rules each fail their test when removed) + a browser test (scan, live difference, filter, review, apply). Suite: 406 OK on Python 3.13 and 3.12; ruff clean.

## Pass 56 - Till correctness: invalid lines, edited sales, owed amounts

- A cart line whose product no longer exists (or belongs to another business) now stops the whole sale with a clear message; before, it was silently skipped and the customer was charged for fewer items than shown.
- Editing a sale (tax/discount) now recalculates subtotal, tax, discount, total and change from what remains after refunds. An unchanged tax/discount keeps its original rate; the audit entry shows old -> new totals, tax, discount and payment.
- Underpaid sales: default behaviour is unchanged (sale kept, balance owed), but the cashier is now told what is owed and the audit log records "OWED x". New opt-in setting `POS_REQUIRE_FULL_PAYMENT=True` (env) refuses underpaid Completed sales; Proforma is never blocked.
- Tests: 9 new in `test_till_integrity.py` (415 total, Python 3.13 and 3.12). No migrations.

## Pass 57 - End-of-day till closing

- New **Close the Till** page (Sales menu, voice: "close the till", "cash up", "end of day"). The cashier counts cash, mobile money, card and bank transfers and enters the totals; the expected amounts are hidden until the close is saved (blind count).
- Expected per method = money kept from Completed / Partially Refunded sales since the previous close (the smaller of paid and sale value, so change and refunded parts are excluded), minus refunds made in the period on sales from earlier periods. Pro-forma and fully refunded sales never count. The first close starts at the beginning of the local day.
- Each close is a permanent record (`TillClosing` + `TillClosingLine`, migration `sales/0003_till_closing`): period, who closed, expected, counted, difference per method and in total. The activity log says "balanced", "OVER by x" or "SHORT by x".
- Access: every selling role can close and open its own close; the history list and CSV are Admin / Branch Manager only. Tenant-isolated.
- Tests: 15 in `test_till_closing.py` (430 total on Python 3.13 and 3.12). Mutations (paid instead of kept, no earlier-period refunds, no period start) each fail a test.
- Note: refunds of earlier-period sales are valued from the item prices scaled by the sale's own tax/discount ratio; exact for sales made through the till.

## Pass 58 - Sales summary & tax report

- New **Sales Summary & Tax** page (Sales menu; voice: "sales summary", "tax report", "profit by category") with a date range (default: this month, max 366 days, reversed dates swapped, bad dates fall back) and a CSV export.
- Shows totals (sales, subtotal, discounts, tax collected, takings, profit) and breakdowns by tax (taxable amount and tax collected), payment method, category (units, revenue, profit) and day.
- Same rule as the dashboard for what counts (Completed and Partially Refunded; refunds lower every figure; pro-forma excluded), local days, no `__date` lookups, computed in Python so results match on every database.
- Admin / Branch Manager only; tenant-isolated; CSV cells are formula-safe. No migrations.
- Tests: 7 in `test_sales_summary.py` (437 total on Python 3.13 and 3.12); three mutations each fail a test.

## Pass 59 - Speed and scale: indexes

- Index-only migrations (no data changes, nothing dropped): `sales/0004` (Sale by business+date and business+status+date; Refund by business+date), `inventory/0005` (stock history by business+date), `dashboard/0002` (alerts by business+read+date; AI chat by business+user+date), `accounts/0004` (activity log by user+date). These match the queries the till, dashboard, reports, till closing, alerts and activity log run most.
- Tests (`test_performance.py`, 4): the dashboard-style sale query and the refund-by-period query use the new indexes (EXPLAIN QUERY PLAN), and the sales history and summary pages issue no extra queries as sales grow.
- 441 tests on Python 3.13 and 3.12. On a large PostgreSQL/MySQL database, building an index can lock a table briefly: run `migrate` at a quiet time (PostgreSQL: or create the indexes `CONCURRENTLY` by hand first).

## Pass 59b - Index migrations can be run again (MySQL fix)

- Reported: on MySQL, `migrate` stopped at `dashboard.0002` with "Duplicate key name 'aichat_biz_user_idx'". MySQL cannot roll back schema changes, so a run that stopped part-way (or indexes created earlier) leaves an index behind, and the migration then fails when repeated.
- Fix: the four index migrations (`accounts/0004`, `dashboard/0002`, `inventory/0005`, `sales/0004`) now use `AddIndexIfMissing` (`accounts/migration_ops.py`), which checks the database first and skips an index that already exists. Safe on a fresh database, a half-migrated one and on PostgreSQL/SQLite; reversing is equally tolerant.
- Tests: `test_index_migrations.py` (2): forward when the index already exists, and back-and-forward again. With a plain `AddIndex` the first test fails. 443 tests on Python 3.13 and 3.12.

## Pass 60 - Database health check (MySQL engine)

- Reported: `dashboard_businessalert` was "marked as crashed" (MySQL error 145), the likely cause of the earlier Business Alerts HTTP 500. The fix is a table repair in MySQL (`REPAIR TABLE`), not a code change.
- New system check `accounts.W001` (`accounts/db_checks.py`, runs with `migrate` and `manage.py check --database default`): on MySQL/MariaDB it lists this project's tables that are not InnoDB, with the hint to back up and `ALTER TABLE <name> ENGINE=InnoDB;`. Non-InnoDB tables cannot roll back a failed sale or stock change and are the ones that crash after an unclean shutdown.
- It only warns: it never changes anything, ignores other databases and never stops start-up if it cannot read the catalogue.
- Tests: 4 in `test_db_checks.py` (447 total on Python 3.13 and 3.12); inverting the rule fails them.

## Pass 61 - Sale Details scrolling and an accessibility pass

- **Sale Details drawer (Sales History):** the drawer was taller than the screen (885 px in a 600 px window), so the bottom of a long sale was cut off with nothing to scroll. It now fits the screen height (`100dvh`) and its body scrolls with a thin scrollbar, without scroll-chaining to the page behind. Browser test with a 40-line sale; it fails without the fix.
- **Accessibility:** every main page was scanned with axe-core (WCAG 2 A/AA). Critical findings are all fixed: fields without labels, an icon-only close button, the business logo without alt text. A new `static/js/a11y-names.js` links neighbouring labels to their fields, names unlabeled fields from placeholder/name, names icon-only buttons from their icon and gives decorative images an empty alt; it re-runs when a page adds content and never changes how anything looks.
- Contrast findings dropped from 192 to 47 (muted grey text, sidebar section titles, version labels; the sidebar and page footer had been sharing one class). What remains are scattered one-offs, mostly the brand indigo at 4.46:1 (needs 4.5:1).
- Tests: 2 browser tests (449 total on Python 3.13 and 3.12).

## Pass 62 - Summary emails and a background job queue

- **Email summaries** (Admin only; sidebar "Email summaries", voice "email summaries"): per business, Off / Every day / Every week, optional extra addresses (validated, max 10), "Send me a test now", and a list of recent sends with a "Try again" button for failures. Daily covers today, weekly the last 7 days; sent at `DIGEST_SEND_TIME` (default 20:00 local) and, for weekly, on `DIGEST_WEEKLY_DAY` (default 0 = Monday). Recipients: business owner, active Admin staff with an email, plus the extra addresses. The email (text + HTML) shows takings, tax, discounts, profit, payment methods, five best sellers, low/out-of-stock counts and whether the till was closed (balanced / over / short). Figures come from the same code as the Sales Summary report.
- **Job queue** (`BackgroundJob`, `accounts/jobs.py`): work is saved first, claimed with one atomic UPDATE (safe with several workers), retried after 5 min, 30 min, 2 h and 6 h, then marked failed; jobs left "running" for 15 minutes after a crash are re-queued; the same key never makes two jobs (one summary per business per day). A job with nothing to do (switched off, no address) is recorded as done, not retried.
- **Where it runs:** a worker thread inside the web process (`JOBS_AUTO`, default on, same rules as the backup scheduler: never for management commands or tests), or `python manage.py run_jobs --loop` as a separate worker, or `python manage.py run_jobs` every minute from cron / Windows Task Scheduler (set `JOBS_AUTO=False` then). Backups keep their own proven scheduler and email outbox.
- The job payload is stored as plain text, not a JSON column, so it works on old MySQL/MariaDB (XAMPP). Migration `accounts/0005_email_summary_and_jobs` (two new tables).
- Tests: 17 in `test_summary_emails.py` (466 total on Python 3.13 and 3.12). Mutations (include non-Admins, no retry limit, ignore the send time) each fail a test.
- Needs `EMAIL_HOST` settings to send real mail; with none, Django prints the email to the console.

## Pass 63 - Dashboard stock windows (blurred page) fixed and redesigned

- **Cause:** a layout rule (`layout-fix.css`) treats every direct child of `.wrapper` as a page section, so it gave the stock pop-up a left margin, padding and `z-index: 1`. Bootstrap's dim backdrop (z-index 1050) therefore covered it: the page looked blurred and the window could not be clicked. The same rule is now skipped for modals and drawers (using `:not(:where(...))` so the rule's specificity, and the collapsed-menu layout, is unchanged), and a new `static/js/modal-portal.js` moves a pop-up directly under `<body>` when it opens (unless it is inside a form), so layout containers can never trap one under the backdrop again.
- **Windows redesigned** ("Products running low" / "Products out of stock"): opens at once with a loading state, one instance (no stacked backdrops on repeat clicks), title matching the card, a count line ("3 products running low", "1 of 3 shown"), search that works as you type, lowest stock first, coloured badges ("Out of stock" / "N left"), the usual reorder quantity, a Restock link per product (only for roles allowed to restock), an "Open inventory" button, a scrolling list, a clear error message with the HTTP status when loading fails, and an empty-state message.
- API (`/api/inventory-modal/`): sorted by stock then name; adds `restock_url`, `unit`, `reorder_quantity`. The low/out definitions are unchanged and still match the cards (low = 1 to 5 units).
- Tests: 2 browser tests (modal is clickable above the backdrop, one backdrop after repeated opens, sorting, search, close, error state; fails without either fix) and 2 API tests. 470 in total on Python 3.13 and 3.12.

## Pass 64 - Database correctness on MySQL (SKU rule, "today" counters, strict mode)

- **SKU uniqueness on every database:** the old "one SKU per business" rule was a conditional constraint, which MySQL silently does not create (your migrate output: "MySQL does not support unique constraints with conditions"), so duplicates were possible there. It is now a plain unique constraint on (business, SKU): several products without a SKU are still fine because NULLs never clash. Migration `inventory/0006_sku_unique_on_every_database` first turns empty SKUs ("") into "no SKU", then, if real duplicates exist, stops with a readable list of the products to rename (business, SKU, product ids and names) instead of a database error; it can also be re-run safely after a partial MySQL run (`AddConstraintIfMissing`).
- **Four remaining `__date` lookups removed** (goods receipts "today", stock-history "today", and the "staff joined today" counts in two views) using a new `day_range(field, first, last)` next to `day_window`: plain date-time ranges that work on MySQL without time-zone tables.
- **MySQL strict mode:** for MySQL/MariaDB connections the app now adds `STRICT_TRANS_TABLES` (`AIBusinessAssistant/dbopts.py`), so over-long or invalid values are rejected instead of silently trimmed (Django's `mysql.W002`). `MYSQL_STRICT_MODE=False` switches it off; an `init_command` you set yourself is respected.
- Tests: 10 in `test_pass64.py` (migration with empty and duplicate SKUs, database constraint, strict-mode options, today counters); mutations fail them. 480 tests on Python 3.13 and 3.12.

## Pass 65 - Page size and paging

- **Smaller pages:** the five heaviest templates no longer carry their styles and scripts inline in every response. They now load them from cached static files (hashed and compressed by WhiteNoise in production): `static/css/{pos-page,dashboard-page,sales-history-page,category-page,sidebar}.css` and `static/js/{pos-page,dashboard-page,sales-history-page,category-page,sidebar}.js`. HTML per page: Sales 100 KB -> 19 KB, Dashboard 50 KB -> 10 KB, Sales History 48 KB -> 15 KB, Categories 40 KB -> 11 KB, sidebar (on every page) 37 KB -> 19 KB. The few template values the scripts needed (page number, URLs, user/business ids) are passed in a tiny nonce'd config line (`POS_CONFIG`, `DASH_CONFIG`, `SIDEBAR_CONFIG`); the scripts run at the same place in the page as before, so behaviour is unchanged. All 62 browser tests (POS, voice, dashboard, drawers, collapse, phone layouts...) pass against the extracted files.
- **Paging:** the survey flagged several lists, but only Product Nicknames was really unpaged (suppliers, warehouses, transfers, templates, taxes, discounts, categories, purchases, orders, receipts, payments, stock takes, closings, activity log and history are all paged already). Nicknames now show 25 per page with search by nickname or product, using the shared pager. The stock-take counting page deliberately stays one page: its search, barcode-scan jump and "only not counted" filter work over the whole list.
- Guard tests: no inline `<style>` and a size budget for the five templates; paging/search/bad page numbers/tenant isolation for nicknames. 483 tests on Python 3.13 and 3.12.

## Pass 66 - Faster tests

- Full suite: about 9 minutes -> about 4 minutes (486 tests, Python 3.13 and 3.12). Quick mode (everything except the browser tests): about 130 s -> about 20 s.
- Three causes fixed: (1) tests use a fast password hasher (tests only: the real hashers are untouched); (2) browser tests sign in with a session cookie instead of typing into the login form every time (one test still uses the real form); (3) browser tests are tagged `browser` so they can be skipped.
- `python run_tests.py` (quick), `python run_tests.py full`, `python run_tests.py browser`, or any `manage.py test` argument; documented in `docs/OPERATIONS.md`. Running with `--parallel` was measured and gave no gain on a 2-core machine, so it is not the default.
- Tests: the real login form still signs you in (browser), browser tests are tagged, the script's modes.

## Pass 67 - Staff role badges

- Reported: on the Staff list (dark theme) the role column looked bad: "Branch Manager" was almost invisible (grey on dark), Sales was dim, and Admin was a red "danger" badge although a role is not a warning. Cause: Bootstrap's 10%-opacity tints with `text-warning` / `text-danger`, which only work on a white page.
- New `static/css/role-badges.css`: one calm colour per role (Admin violet, Branch Manager blue, Sales green, Cashier teal, anything else slate), each with its own light and dark palette and a small dot so colour is not the only cue. No red or amber: those colours now only mean warnings. Pill shape, no wrapping, works on phones.
- Tests: each role gets its class; every foreground/background pair is at least 4.5:1 in both themes and no role uses a warning colour (computed from the CSS file). Checked with screenshots in light and dark. 488 tests on Python 3.13 and 3.12.

## Pass 68 - MySQL storage engine tool and test-runner hardening

- From your test output: the test database showed "49 table(s) are not InnoDB", so your MySQL's default engine is still MyISAM (older XAMPP default). New command `python manage.py convert_innodb` (dry run by default) and `--apply` convert this project's tables one at a time, continue past a failing table and report what is left; MySQL/MariaDB only. Steps and the `my.ini` setting (`default-storage-engine=InnoDB`) are in `docs/OPERATIONS.md`. The default engine is deliberately not forced from the app: a new InnoDB table that references a MyISAM table fails on MySQL, so convert first.
- `python run_tests.py` now always tests the project's own package (`AIBusinessAssistant.tests`), so a leftover `tests` folder from an older copy cannot break it, and it prints a note naming such a folder. (Your plain `manage.py test` error, "module incorrectly imported", is that leftover; extracting the new zip into a fresh folder avoids it.) `run_tests.py runs` was only a typo for a test name.
- Tests: 5 new (convert dry run / apply / failure / non-MySQL, stale-folder notice, run modes). The module tests you ran already pass on Python 3.8.
- A dashboard browser test read the revenue card before it had loaded (a timing race made more likely by the faster sign-in); it now waits for the value.

## Pass 69 - Page language (offline translation)

* Seven languages: English (default), French, Spanish, Portuguese, Arabic (right to left), Twi, Hausa. Globe icon in the
  top bar and a selector on sign-in/password pages; choice kept in a cookie (`ui_lang`).
* Works fully offline: `translations/<code>.json` (about 1,300 texts each) is served as `/i18n/<code>.js` by
  `AIBusinessAssistant/uilang.py` and applied in the browser by `static/js/i18n.js` (text, placeholders, titles,
  aria-labels, alt text, button values; also content added later by scripts; chart legends; alert/confirm boxes).
  No template had to be rewritten, and untranslated text stays English.
* Arabic: `<html dir="rtl">`, `static/css/rtl.css` moves the sidebar, top bar, footer and spacing helpers (desktop,
  collapsed menu and phone checked).
* Not translated: receipts/invoices/emails, voice control, date and axis labels. See `docs/TRANSLATIONS.md`.
* Tools: `scripts/i18n_extract.py`, `scripts/i18n_merge.py`. Tests: `tests/test_language.py`, two browser tests.

## Pass 70 - Receipts, invoices, PDFs and e-mailed summaries in the business's language

* New setting `Business.document_language` (migration `business/0002_document_language`, a plain column add) on the
  Business Profile page. Receipts/invoices follow it (or `?lang=` from the picker on the page); PDFs support fr/es/pt
  (other languages print in English: standard PDF fonts); e-mailed summaries support every language.
* `uilang.translate_text/translate_html` (server side, same catalogs), `{% tr %}` template tag
  (`accounts/templatetags/uitext.py`), e-mail templates rewritten with it (English output unchanged).
* Fixed an existing bug: the single-sale PDF (`sale_pdf`) always failed with a template error (`item.name`).
* Tests: `tests/test_document_language.py` and a browser test for the receipt picker/print hiding.

## Pass 71 - Permissions check (safe switch from audit to enforce)

* New Admin-only page **Permissions check** (sidebar, voice "permissions check"; always Admin-only whatever `RBAC_MODE` is).
  It shows a verdict (Ready to enforce / Review first / Keep watching / Enforcing / Checks off), who has been turned away
  in the last 30 days in plain page names, what each role cannot open, every person with their role, and warnings that
  would cause a lock-out (owner not an active Admin, no active Admin, people with no role).
* Logic in `accounts/rbac_readiness.py` (own business only), page in `accounts/permissions_views.py`.
* Switch-over: `RBAC_MODE=enforce` in `.env` then restart; set back to `audit` to undo.
* The new page's text has no translations yet (shows in English in every language).
* Tests: `tests/test_permissions_check.py`.

## Pass 72 - Database foreign keys (MySQL)

* `python manage.py add_foreign_keys [--apply] [--app NAME]` (`accounts/fk_tools.py`): finds every link Django expects,
  checks which exist in the database, counts orphan rows (with example ids) and, with `--apply`, adds only the safe
  ones. Never deletes or edits data. Refuses unless every table is InnoDB; MySQL/MariaDB only.
* Tests: `tests/test_foreign_keys.py` (planning, orphan counting, SQL text, refusal on other databases). The ALTER itself
  could not be run against a real MySQL here.

## Pass 73 - Process Refund window redesign

* New layout (same form fields and same server rules): header with the receipt and customer, three summary tiles
  (sale total, items still refundable, units already refunded), item cards with a custom checkbox, price, bought/refunded/left
  chips, a - / + quantity stepper that cannot pass what is left, a live line amount, Select all/none, quick reason chips
  (Customer changed mind, Damaged item, Wrong item, Expired product), and a footer that shows the running refund value
  (before tax and discount) with Confirm disabled until something is selected and a one-tap guard against double sending.
* Full-screen on phones, the floating voice/assistant buttons are hidden while it is open so they cannot cover Confirm.
  Light and dark mode.
* Product names are now escaped when shown (they were inserted as raw HTML before).
* Tests: two browser tests (totals, stepper limits, select none, reason chip, real refund restores stock; phone layout).

## Pass 74 - Refund window: visible, working scroll bar on phones

* Root cause: `ux-refresh.css` gives every `.modal-dialog` a 10px margin on phones, which pushed the full-screen refund window
  10px to the right so its right edge (and the scroll bar) was cut off. The refund window now fills the phone exactly.
* Phones get an always-visible, draggable scroll bar (tap the bar to jump a page) and a "Scroll for more" hint while there is
  more below; the window uses the dynamic viewport height so the Confirm button stays on screen when the browser bar moves.
  Desktops keep a thin, always-visible native bar. Test: `test_refund_window_scrolls_on_a_phone_with_a_visible_draggable_bar`.

## Pass 75 – Sale Details drawer: close button and click-outside

**Problem:** on Sales History the Sale Details drawer had no usable close button and clicking outside did nothing.

**Root causes:** the top bar (z-index 1060) and sidebar (1055) sat above the drawer (1045), covering its close button; and Bootstrap placed the dark backdrop inside `.wrapper`, where `layout-fix.css` styled it like a page section (relative, z-index 1), so it never covered the page.

**Fix:** drawer moved to `<body>` on load; drawer z-index 1085 and backdrop 1080; a clear round close button (`.sd-close`); `layout-fix.css`/`rtl.css` exclude `.offcanvas`, `.modal` and backdrops from the page-section rules; floating voice/assistant buttons hidden on phones while the drawer is open. Closes by button, outside click or Escape. Browser test added (desktop and phone). 544 tests pass on Python 3.13 and 3.12.

## Pass 76 – Sales report PDF column overlap

Receipt numbers in the Sales Report PDF ran into the Customer column (equal-width columns, 10px padding). `templates/sales/sales_report_pdf.html` now uses explicit column widths, 6px padding and 10px text; Total is shown to two decimals. Checked by rendering the PDF against the user's attached sample.

## Pass 77 – Dates, chart month labels and the Permissions check page in every language

- **Dates:** month and weekday names inside dates ("29 Dec 2026", "Mon, 29 Dec") are translated into French, Spanish, Portuguese, Arabic, Twi and Hausa. Names live in `DATE_NAMES` in `AIBusinessAssistant/uilang.py` and are sent with the language catalog. A bare word such as "May" or "Sun" is only changed when a number sits next to it, so ordinary sentences are untouched. Chart axes and tooltips (dashboard charts and the product insights stock chart) use `window.uiDate`. Receipts, invoices and reports in French, Spanish and Portuguese get translated dates too (`translate_dates`, used by `translate_text`).
- **Permissions check page:** every sentence, table heading, page name (about 130) and verdict message is in all six catalogs. The page template was reworded into whole phrases so each can be translated; `scripts/i18n_extract.py` now also reads the page names and messages from `accounts/rbac_readiness.py`.
- **Catalogs:** strings added since Pass 69 (refund window, drawer) filled in; entries for text that no longer exists removed. Twi and Hausa have not been reviewed by native speakers; a few Twi phrases I was unsure of (till closings, batches, "optional") are left in English on purpose.
- 549 tests pass on Python 3.13 and 3.12.

## Pass 78 – Taxes and discounts applied automatically

**Before:** the cashier had to tap one tax and one discount before every payment, and a sale could only carry a single tax.

**Now:** every active tax and every running discount (active and inside its start/end dates) is added to the sale automatically, and the checkout screen shows them already ticked with a live line for each in the receipt preview (e.g. "VAT (15%)", "NHIL (2.5%)", "Loyalty (10%)"). A chip can still be tapped to leave one out of that one sale; "No Tax" / "None" clears a row.
- **Switch:** Business profile › "Apply active taxes and discounts to every sale automatically" (default on). Off = nothing is ticked and the cashier picks by hand, as before, but now several can be ticked.
- **Maths:** each tax and discount is worked out on the subtotal, rounded to the cent and added up; combined discounts never take a sale below zero. The screen and the server use the same rules.
- **Records:** new `SaleCharge` table keeps each line (name, rate, amount) as it was on the day. Receipts, pro-forma invoices and the single-sale PDF list the lines; old sales without lines look exactly as before. `Sale.tax` / `Sale.discount` still point at the tax or discount when exactly one was used. Refunds scale every line with the items still sold; editing a sale's tax or discount replaces that kind's lines.
- **Compatibility:** screens or scripts that send a single `tax` / `discount` get exactly that; sales sent with neither get the automatic charges (when the switch is on).
- Also fixed: the single-sale PDF printed the tax object instead of its amount.
- Migrations `sales/0005_charges`, `business/0003_charges`. Eight new sentences translated into all six languages. 560 tests pass on Python 3.13 and 3.12.

## Pass 79 – Tax and discounts the way the business chooses (small-shop or larger-POS style)

One pricing engine (`sales/charges.py`) now serves the till, the checkout preview, refunds and sale edits. The admin picks on **Business profile › How tax works**; the defaults reproduce the previous behaviour exactly.

| Setting | Small-shop choice (default) | Larger-POS choice |
|---|---|---|
| Prices and tax | Tax added on top of the price | Prices already include the tax (shown on the receipt, not added again; profit excludes it) |
| Tax and discounts | Tax on the full price | Tax on the price after the discount |
| Tax by product | Off: every tax applies to everything | On: products can be "Tax exempt" and a tax can be limited to categories |
| Automatic charges (Pass 78) | On | Off = cashier ticks by hand |

Discounts can also be limited to categories and given a minimum spend (Discounts page).
- **Per-line shares:** each sale line stores its share of tax and discount (`SaleItem.tax_alloc/discount_alloc`), so refunding an exempt item takes back no tax and refunding a discounted item takes back its discount. Sales made before this pass keep the old even-rate refund maths. `SaleCharge.original_amount` keeps each line's whole-sale amount; `Sale.tax_inclusive` remembers the pricing mode a sale was made with.
- **Checkout preview:** the screen asks the server (`/sales/sales/quote/`, same engine) so what the cashier sees always equals the receipt; a local sum fills in until the answer arrives.
- **Editing a sale's tax/discount** re-prices from the items; whatever was not changed keeps the rates it was sold with.
- **Reports:** the tax report lists each tax separately (VAT and a levy on the same sale no longer collapse into one line).
- **Registration:** the sign-up form leaves the tax settings at their defaults (the Pass 78 switch could otherwise start "off").
- Migrations: `sales/0006_flexible_tax`, `business/0004_flexible_tax`, `inventory/0007_flexible_tax` (Pass 78 migrations untouched). 20 more sentences translated into all six languages. 582 tests pass on Python 3.13 and 3.12.

## Pass 80 – Orphan-row repair and an enforcement dress rehearsal

- **`fix_orphans` command:** finds rows that point at nothing (the 3 that blocked `add_foreign_keys`), shows them with their values and what else would go with them, and with `--apply` saves a JSON copy first, then empties the link (nullable columns) or removes the row, all in one transaction. `--then-add-keys` continues with `add_foreign_keys --apply`. Restore with `loaddata`.
- **Enforcement rehearsal test:** every page that needs no id is opened as Admin, Branch Manager, Sales and Cashier with `RBAC_MODE=enforce`; allowed pages must open without error and not bounce the person, blocked ones must be refused. Passing means the policy table and the pages agree. The sidebar already hides links a role cannot open.
- Go-live checklist for `RBAC_MODE=enforce` added to `docs/OPERATIONS.md`.

## Pass 81 – Clean-up and scanner findings

- The security scanner's medium findings were reviewed. The speech-model installer already checks every archive entry (no absolute paths, `..`, links, devices, size cap) before extracting, and the foreign-key tool's SQL only uses table and column names read from Django's own model list. Both are now annotated so the scanner stays quiet; behaviour is unchanged.
- Correction to an earlier note: production HTTPS, secure cookies and HSTS were already switched on in `settings.py` when `DEBUG=False`. The deploy-check warnings only appear on a development machine.
- Removed 11 templates that nothing referenced.

## Pass 82 – Expenses and net profit

- New **Expenses** page (Sales menu, Admin and Branch Manager): record rent, wages, transport and other costs with category, date, how it was paid and a reference; edit, delete, search, filter by period and category, export CSV. Default categories are created on first visit; a new one can be typed in the form.
- Sales summary now shows **Gross profit, Expenses and Net profit**, an expenses-by-category table, and the same in its CSV.
- An expense paid in cash **from the till** lowers the cash the till closing expects, so the drawer count stays honest.
- New tables `ExpenseCategory` and `Expense` (migration `sales/0007_expenses`); run `python manage.py migrate`. All five new pages are in the permission policy and translated into the six languages.

## Pass 83 – The till keeps working without internet

- **Installable:** the app now has a manifest and icons, so the till can be added to a phone, tablet or computer home screen and opens like an app.
- **Opens offline:** a service worker (`/sw.js`) keeps the app's files and the last copy of the till page on the device. When the connection is down the till page still opens with the products it last loaded. It only handles same-origin GET requests; it never stores a POST, other pages or other websites. Signing out or opening the login page clears the saved till page.
- **Sales while offline:** if the internet is down at checkout the sale is saved on the device (`localStorage`, one queue per business) instead of failing, the cart is cleared and a status bar shows how many are waiting.
- **Safe sending:** when the connection returns (or every 30 seconds, or with **Send now**) each saved sale is replayed, in order, through the normal checkout code (same pricing, tax, stock and till rules). Each sale has its own one-time token, so one that was already received is never recorded twice. The sale keeps the time it was rung up (accepted only if within the last 3 days). A sale the server refuses (for example the stock ran out) stays in the bar with the reason and can be retried or discarded; if the person is signed out, everything stays saved until they sign in.
- **Limits to know:** the receipt for an offline sale is created only after it is sent; product search, barcode lookup, new customers and stock figures use what the page had when it was last loaded; a till closing counts a sale in the period it was recorded in, so send saved sales before closing the till.
- Nothing in the database changed (no migration). Tests: `test_offline_till.py` and a browser test that goes offline, sells, comes back online and checks the sale arrives once.

## Pass 84 – Customer credit and debtors

- **Debtors page** (Sales menu): every customer who still owes money on sales that were not paid in full, biggest debt first, with the oldest unpaid sale, last payment, total owed and how much is more than 30 days old; CSV export for managers.
- **Customer statement** (also a coins button on the Customers page): every unpaid sale and every payment in date order with a running balance.
- **Taking a payment:** amount (never more than is owed), how it was paid, reference; each gets a numbered, printable receipt (`PAY-000001`). Managers can delete a payment (it is owed again). Everything is written to the activity log.
- **Credit limit:** optional per customer (empty = no limit, as before). A sale that would take the customer past it is refused at the till with a clear message and nothing is recorded; paying part at the till keeps a sale within the limit. Setting a limit is for Admin, Branch Manager and Sales.
- **Till:** money customers pay later counts in the till's expected cash (cash) or the matching method for the period it was received.
- **How the balance works:** nothing is stored. A customer owes the unpaid part of each completed or partly-refunded sale minus the payments received, worked out each time (`sales/debt.py`), so it cannot drift from the sales. A sale with no customer chosen cannot be tracked; the till now says so.
- **Roles:** Debtors, statements, payments and receipts for everyone who sells; CSV and deleting a payment for Admin and Branch Manager.
- New table `CustomerPayment` and field `Customer.credit_limit` (migration `sales/0008_customer_credit`; run `migrate`, then `convert_innodb --apply` and `add_foreign_keys --apply` unless `default-storage-engine=InnoDB` is set). Translated into the six languages.

## Pass 85 – Debtor reminders and the dashboard debtors card

- **Reminders:** on the Debtors page and on each customer's statement: an **Email** button (sent through the server's mail settings), an **SMS** button and a **WhatsApp** button. The SMS and WhatsApp buttons open the phone's or computer's own messaging app with the message already written, so no SMS gateway or fee is needed; the person presses send. Local numbers starting with 0 get the country code `DEFAULT_PHONE_COUNTRY_CODE` (default `233`, Ghana); numbers with `+` or `00` are used as they are.
- **Email all debtors** (Admin and Branch Manager): emails everyone who owes and has an email address. Nobody gets more than one email reminder every 24 hours, whether sent one by one or in bulk; skipped customers are counted in the message. Every reminder is written to the activity log. A mail server problem shows a message instead of an error page.
- **Dashboard:** a new "Owed by customers" card with the total owed, the number of customers, the amount owed for more than 30 days, and the five biggest debtors, each linking to their statement.
- No database change. Translated into the six languages.

## Pass 86 – MySQL backups and automatic debtor reminders

- **Backups on MySQL / MariaDB:** the automatic backup failed with "Unsupported database engine for backup: django.db.backends.mysql" because only SQLite and PostgreSQL were supported. MySQL is now supported (`accounts/mysql_backup.py`): `mysqldump` is used when found (PATH, `MYSQLDUMP_PATH`, or the usual XAMPP / WAMP / Laragon / MariaDB / MySQL folders), with the password passed in a temporary options file rather than on the command line; when it is not found or fails, the app writes the dump itself so a backup is always made. `restore_database` now works on MySQL too (the `mysql` program, or the built-in runner for backups the app wrote). The pre-restore safety snapshot works the same way. Tested here with a simulated MySQL connection and fake dump tools; not against a real MySQL server.
- **Automatic debtor reminders:** on the Debtors page (Admin and Branch Manager) switch on weekly emails, choose the day and the minimum days a debt must have been owed. Each chosen day after `DEBTOR_REMIND_TIME` (default 09:00) the background job queue emails every debtor with an email address, skipping anyone reminded in the last 6 days (by hand or automatically) and debts younger than the minimum. The page shows when it last ran and what it did; every automatic reminder is in the activity log. New table `DebtorReminderSetting` (migration `sales/0009_debtor_reminders`).

Settings: in DEBUG mode `ALLOWED_HOSTS` from .env is now added to localhost, so a phone or an https tunnel can reach `runserver` (see 'Trying the app on a phone' in docs/OPERATIONS.md).

Install button: a download icon in the top bar (hidden once the app is installed). On Android/desktop Chrome and Edge it opens the browser install prompt; on iPhone it explains Share > Add to Home Screen. The service worker is now registered on every page, not only the till.

## Render deployment prepared

- `render.yaml` takes `DATABASE_URL` from the dashboard (external Postgres such as Neon, or Render's own); `RBAC_MODE` and `CSP_MODE` are set to `enforce`; the operator account can be created from `DJANGO_SUPERUSER_*` variables during the build (`build.sh`), because the free plan has no shell. Step-by-step guide and free-plan limits: `docs/RENDER.md`.
- Database connections are health-checked before reuse (`conn_health_checks`), so a sleeping external Postgres does not cause dropped-connection errors.

Render: `.python-version` and `PYTHON_VERSION` in render.yaml pin Python 3.12.10 (Render had picked 3.15, where psycopg-binary 3.2.13 has no build).

## Pass 87 - Backups that work on Render (no `pg_dump` needed)

Render's Python runtime has no PostgreSQL client tools, so the Postgres backup used to fail with "pg_dump not found".

- New `accounts/json_backup.py`: exports every table's rows as a Django JSON fixture (`dumpdata --natural-foreign`, leaving out contenttypes, permissions, sessions and the admin log, which `migrate` rebuilds).
- `backup_service.create_backup` uses it automatically when the engine is PostgreSQL and `pg_dump` is missing. `BACKUP_FORMAT=json` forces it on any engine. Files are named `db-<stamp>.json.gz`. Where `pg_dump` exists nothing changes.
- `restore_database` accepts `.json` / `.json.gz` on any engine: it checks the file is a data backup, takes the usual safety snapshot, runs `flush` and `loaddata`, then `migrate`. Because the structure is rebuilt by migrations, a JSON backup can also move data between engines (for example MySQL to Postgres).
- Listing, download, email, encryption and pruning already work on any `db-*.gz`, so they needed no change.
- Tests replace the old "missing pg_dump" test and add a JSON round trip, a restore-command test and a file-validation test.

Render notes: the free disk is erased on every deploy and restart, so set `BACKUP_EMAIL_TO` (Brevo works) so each backup is emailed, or download from the Backups page. The free service sleeps when idle, so the 02:00 schedule only runs if the app is awake. Download a backup before each redeploy.
