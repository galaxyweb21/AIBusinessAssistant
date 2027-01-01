"""Voice-navigation command catalogue (served to static/js/voice-nav.js).

Only routes the current user may reach are offered, so the spoken vocabulary
matches the role (RBAC enforce mode). No destructive routes are ever included.
"""
from django.conf import settings
from django.urls import NoReverseMatch, reverse

from accounts.rbac import Access, enforcing

# (url_name, label, phrases) - first phrase is shown in the help dialog.
CATALOGUE = [
    ("index", "Dashboard", ["dashboard", "home", "main page", "overview"]),
    ("sales", "Point of sale", ["point of sale", "sales", "new sale", "till", "pos", "cashier", "cash register", "checkout", "register"]),
    ("sales_summary", "Sales summary report", ["sales summary", "summary report", "tax report", "profit by category", "takings report", "sales by category", "tax summary"]),
    ("email_summaries", "Email summaries", ["email summaries", "email summary", "daily summary", "weekly summary", "summary emails", "daily report email"]),
    ("permissions_check", "Permissions check", ["permissions check", "permissions", "who can do what", "access check", "role check"]),
    ("till_close", "Close the till", ["close the till", "close till", "end of day", "end of day close", "cash up", "close the day", "till closing", "close register"]),
    ("till_closing_list", "Till closings", ["till closings", "closing history", "till history", "cash up history"]),
    ("view_sales", "Sales history", ["sales history", "view sales", "all sales", "orders", "transactions", "what we sold", "sold today", "sales report", "sales reports", "reports", "receipts", "print receipt", "past sales", "sale records", "sales record"]),
    ("customers", "Customers", ["customers", "clients", "customer list"]),
    ("view_inventory", "Inventory", ["inventory", "stock", "products", "stock list", "low stock", "running out", "out of stock", "stock levels"]),
    ("inventory", "Add product", ["add product", "new product", "create product"]),
    ("inventory_history", "Inventory history", ["inventory history", "stock history", "stock movements"]),
    ("category_list", "Categories", ["categories", "category", "product categories"]),
    ("supplier_list", "Suppliers", ["suppliers", "vendors"]),
    ("purchase_list", "Purchases", ["purchases", "purchase list"]),
    ("purchase_order_list", "Purchase orders", ["purchase orders", "orders to suppliers", "orders from suppliers", "supplier orders"]),
    ("goods_receipt_list", "Goods receipts", ["goods receipts", "receiving", "goods received"]),
    ("warehouse_list", "Warehouses", ["warehouses", "warehouse"]),
    ("transfer_list", "Stock transfers", ["transfers", "stock transfers", "move stock", "transfer stock"]),
    ("stocktake_list", "Stock take", ["stock take", "stocktake", "stock count", "count stock", "inventory count", "stock taking"]),
    ("expiry_dashboard", "Expiry tracking", ["expiry", "expiry dashboard", "expiring products", "expired products", "expired items", "about to expire", "expiring soon", "expiry dates", "products about to expire", "products expiring"]),
    ("tax_list", "Taxes", ["taxes", "tax settings", "tax"]),
    ("discount_list", "Discounts", ["discounts", "discount settings"]),
    ("create_supplier", "Add supplier", ["add supplier", "new supplier"]),
    ("supplier_payment_history", "Supplier payments", ["supplier payments", "payment history", "supplier payment history"]),
    ("create_purchase", "New purchase", ["new purchase", "record purchase", "add purchase"]),
    ("create_purchase_order", "New purchase order", ["new purchase order", "create purchase order"]),
    ("category_create", "Add category", ["add category", "new category"]),
    ("warehouse_create", "Add warehouse", ["add warehouse", "new warehouse"]),
    ("transfer_create", "New stock transfer", ["new transfer", "new stock transfer"]),
    ("select", "Print labels", ["print labels", "labels", "barcode labels"]),
    ("template_list", "Label templates", ["label templates", "templates"]),
    ("template_create", "New label template", ["new label template", "add label template"]),
    ("register_staff", "Add staff", ["add staff", "new staff", "new employee", "create staff", "register staff", "hire staff"]),
    ("staff_list", "Staff", ["staff", "employees", "team", "staff list"]),
    ("staff_profile", "My profile", ["my profile", "profile", "account"]),
    ("business_profile", "Business profile", ["business profile", "business settings", "company profile", "settings"]),
    ("change_password", "Change password", ["change password", "password"]),
    ("product_aliases", "Voice nicknames", ["voice nicknames", "product nicknames", "nicknames"]),
    ("add_batch", "Add expiry batch", ["add batch", "new batch", "add expiry batch"]),
    ("create_goods_receipt", "New goods receipt", ["new goods receipt", "receive goods", "add goods receipt"]),
    ("tax", "Add tax", ["add tax", "new tax"]),
    ("discount", "Add discount", ["add discount", "new discount"]),
    ("activity_log", "Activity log", ["activity log", "activity", "audit log", "audit trail", "who did what"]),
    ("backup_status", "Backups", ["backups", "backup page", "database backups"]),
]

# What each page is for. Read out on "what is this page" / "describe this page" (and shown in help).
DESCRIPTIONS = {
    "index": "The dashboard. It shows today's sales, profit, stock alerts and charts, and has the AI assistant for questions about your business.",
    "sales": "The point of sale. Tap or say products to add them to the cart, choose a customer, tax, discount and payment method, then complete the sale to print a receipt. You can also create a pro forma invoice.",
    "sales_summary": "Sales summary report. Pick a date range and see takings by tax, payment method and category with profit, day by day, and export it to CSV.",
    "email_summaries": "Email summaries. Choose a daily or weekly sales summary email, add addresses, send a test and see recent sends.",
    "permissions_check": "Permissions check. See what each role can open, who has been turned away, and whether it is safe to switch permissions from audit to enforce.",
    "till_close": "Close the till. Count the cash, mobile money, card and bank transfers, and see how they compare with what the sales say.",
    "till_closing_list": "Till closings. Every end-of-day close with what was expected, what was counted and the difference.",
    "view_sales": "Sales history. Every sale with its receipt number, customer, amount, profit and status. Search by receipt or customer, filter by status, open receipts and export to CSV or PDF.",
    "customers": "Your customer list with contact details and purchase history. Search by name or phone and add new customers.",
    "view_inventory": "The product list with stock levels, prices and categories. Search or filter products, edit them and watch low stock.",
    "inventory": "A form for adding a new product: name, category, prices, stock quantity, barcode and supplier.",
    "inventory_history": "A log of every stock movement: restocks, sales, adjustments and transfers, with who did it and when.",
    "category_list": "Product categories. Create, rename and reorder the groups your products belong to.",
    "category_create": "A form for adding a new product category.",
    "supplier_list": "Your suppliers with contact details and what you owe them.",
    "create_supplier": "A form for adding a new supplier.",
    "supplier_payment_history": "Payments made to suppliers, with dates, amounts and methods.",
    "purchase_list": "Purchases recorded from suppliers, with totals and payment status.",
    "create_purchase": "A form for recording a purchase of stock from a supplier.",
    "purchase_order_list": "Purchase orders sent to suppliers, and whether they are pending, approved or received.",
    "create_purchase_order": "A form for creating a purchase order to send to a supplier.",
    "goods_receipt_list": "Goods receipts: deliveries you have received against purchase orders.",
    "create_goods_receipt": "A form for recording goods that arrived from a supplier.",
    "warehouse_list": "Your warehouses and stock locations.",
    "warehouse_create": "A form for adding a warehouse or stock location.",
    "transfer_list": "Stock transfers between warehouses and their status.",
    "stocktake_list": "Stock take. Count what is on the shelves, compare it with the system and adjust the differences with a record.",
    "transfer_create": "A form for moving stock from one warehouse to another.",
    "expiry_dashboard": "Expiry tracking. Batches that are expired or about to expire, so you can sell or remove them in time.",
    "add_batch": "A form for adding a product batch with its expiry date.",
    "tax_list": "Tax rates applied to sales, such as VAT.",
    "tax": "A form for adding a tax rate, such as VAT, to use on sales.",
    "discount_list": "Discounts that can be applied at the till.",
    "discount": "A form for adding a discount that cashiers can apply at the till.",
    "select": "Choose products and quantities to print barcode labels for.",
    "template_list": "Saved label layouts for printing barcodes.",
    "template_create": "A form for designing a new barcode label template.",
    "register_staff": "A form for adding a staff member with a role: admin, branch manager, sales or cashier.",
    "staff_list": "Your team members, their roles and whether they are active.",
    "staff_profile": "Your own profile and contact details.",
    "business_profile": "Your business details: name, address, contact and logo.",
    "change_password": "A form for changing your password.",
    "product_aliases": "Voice nicknames. Give products local or short names so you can say them at the till.",
    "activity_log": "The activity log. Who did what in your business: sales, refunds, stock changes and sign-ins, newest first. Search by person or action, or filter by action.",
    "backup_status": "Database backups. See when the last backup ran, whether it was emailed, run a backup now and download copies. Administrators only.",
}


def build_commands(user):
    access = Access(user) if enforcing() else None
    commands = []
    for name, label, phrases in CATALOGUE:
        try:
            url = reverse(name)
        except NoReverseMatch:
            continue
        if name == "backup_status" and not getattr(user, "is_superuser", False):
            continue                      # backups hold every tenant's data
        if access and not access.may(name):
            continue
        commands.append({"label": label, "url": url, "phrases": phrases, "description": DESCRIPTIONS.get(name, "")})
    return commands


OFFLINE_ENGINE = "vendor/vosk/vosk.js"
OFFLINE_WORKER = "vendor/vosk/vosk-worker.js"
OFFLINE_MODEL = "vosk/model.tar.gz"


def offline_engine():
    """URLs of the bundled in-browser speech engine, or {} when no speech model has been installed.

    The model (about 40 MB) is installed once with ``manage.py install_offline_speech``.
    """
    from django.contrib.staticfiles import finders
    from django.contrib.staticfiles.storage import staticfiles_storage
    from django.templatetags.static import static
    try:
        have_model = bool(finders.find(OFFLINE_MODEL)) or staticfiles_storage.exists(OFFLINE_MODEL)
    except Exception:  # noqa: BLE001 - a storage hiccup must never break page rendering
        have_model = False
    if not have_model:
        return {}
    return {"engine": static(OFFLINE_ENGINE), "worker": static(OFFLINE_WORKER), "model": static(OFFLINE_MODEL)}


def voice_navigation(request):
    user = getattr(request, "user", None)
    if not getattr(settings, "VOICE_CONTROL_ENABLED", True) or user is None or not user.is_authenticated:
        return {}
    return {"voice_nav": {"commands": build_commands(user), "lang": "", "offline": offline_engine()}}
