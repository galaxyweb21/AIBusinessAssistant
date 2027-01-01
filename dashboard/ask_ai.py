"""'Ask about this page' shortcuts.

Each list page offers a few questions the assistant can answer from the business's own records. The link opens the
dashboard chat and asks the question straight away. The URL carries only a short key, never free text, so the page
cannot be used to make the chat say anything: unknown keys are ignored. Questions that touch money, suppliers or
staff are offered to managers only (the chat would refuse them for other roles anyway).
"""
from django.urls import reverse

# key -> (question sent to the chat, manager_only)
PROMPTS = {
    "low_stock": ("Which products are running low on stock?", False),
    "stock_value": ("What is my inventory value?", True),
    "stock_moves": ("Show recent stock movements", True),
    "sales_today": ("What are my sales today?", True),
    "profit_month": ("What is my profit this month?", True),
    "pay_methods": ("Sales by payment method this month", True),
    "refunds": ("How many refunds this month?", True),
    "top_customers": ("Who are my top customers?", True),
    "customer_count": ("How many customers do I have?", False),
    "expiring": ("Which products are about to expire?", False),
    "owed": ("How much do I owe suppliers?", True),
    "suppliers": ("List my suppliers", True),
    "purchases": ("Show my latest purchases", True),
    "open_pos": ("Show my pending purchase orders", False),
    "warehouses": ("Show my warehouses", False),
    "how_sell": ("How do I make a sale?", False),
    "how_refund": ("How do I refund a sale?", False),
}

# url name of the page -> [(key, button label)]
PAGE_ASKS = {
    "view_inventory": [("low_stock", "Which items are low?"), ("stock_value", "Stock value"), ("stock_moves", "Recent movements")],
    "view_sales": [("sales_today", "Sales today"), ("profit_month", "Profit this month"), ("pay_methods", "By payment method"), ("refunds", "Refunds")],
    "sales": [("how_sell", "How do I make a sale?"), ("how_refund", "How do I refund?")],
    "customers": [("customer_count", "How many customers?"), ("top_customers", "Top customers")],
    "expiry_dashboard": [("expiring", "What expires soon?")],
    "supplier_list": [("suppliers", "List suppliers"), ("owed", "What do I owe?")],
    "purchase_list": [("purchases", "Latest purchases"), ("owed", "What do I owe?")],
    "purchase_order_list": [("open_pos", "Pending orders")],
    "transfer_list": [("warehouses", "My warehouses")],
}


def prompt_for(key, is_manager):
    """The question for ``key``, or None when it is unknown or not allowed for this role."""
    entry = PROMPTS.get(key)
    if not entry or (entry[1] and not is_manager):
        return None
    return entry[0]


def ask_ai_links(request):
    """Context processor: the 'Ask about this page' links for the current page."""
    user = getattr(request, "user", None)
    match = getattr(request, "resolver_match", None)
    if user is None or not user.is_authenticated or match is None or match.url_name not in PAGE_ASKS:
        return {}
    from accounts.rbac import user_may_access
    if not user_may_access(user, "ai-chat"):
        return {}
    is_manager = user_may_access(user, "ai-insights")
    index = reverse("index")
    links = [{"label": label, "url": f"{index}?ask={key}"}
             for key, label in PAGE_ASKS[match.url_name] if prompt_for(key, is_manager)]
    return {"ask_ai_links": links} if links else {}
