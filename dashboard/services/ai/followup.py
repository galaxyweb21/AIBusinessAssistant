"""Short follow-ups such as "and last month?", "what about yesterday?" or "and refunds?".

The assistant answers each message on its own, so a bare "and last month?" has no meaning. A short message that
only changes the time period, or (after a lead-in such as "and" / "what about") only names another topic, is
joined to what the user asked before (same user, same business):

    "what is my profit today" + "and last month?"   -> "what is my profit last month"
    "what is my profit last month" + "and refunds?"  -> "how many refunds last month"
    "who are my top customers" + "and suppliers?"    -> "list my suppliers"
"""
import re

# Longest phrases first so "this month" is not read as "this".
PERIOD = r"(?:today|yesterday|this week|last week|this month|last month|this year|all time|overall)"
_PERIOD_RE = re.compile(rf"\b{PERIOD}\b")
_LEAD_RE = re.compile(r"^(?:(?:and|what about|how about|same but for|same for|now|then|for)\b\s*)+")
MAX_WORDS = 6
LOOK_BACK = 8          # earlier messages examined for something to continue

# topic words -> (question the built-in answers understand, does the period matter?)
TOPICS = {
    "profit": ("what is my profit", True), "profits": ("what is my profit", True),
    "sales": ("what are my sales", True), "revenue": ("what are my sales", True),
    "refunds": ("how many refunds", True), "refund": ("how many refunds", True),
    "payment methods": ("sales by payment method", True), "payment method": ("sales by payment method", True),
    "payments": ("sales by payment method", True),
    "top customers": ("who are my top customers", False), "best customers": ("who are my top customers", False),
    "customers": ("how many customers do i have", False),
    "suppliers": ("list my suppliers", False), "supplier": ("list my suppliers", False),
    "what i owe": ("how much do i owe suppliers", False), "debts": ("how much do i owe suppliers", False),
    "purchases": ("show my latest purchases", False),
    "purchase orders": ("show my pending purchase orders", False),
    "expiry": ("which products are about to expire", False), "expiring": ("which products are about to expire", False),
    "low stock": ("what is low stock", False), "stock": ("what is low stock", False),
    "taxes": ("what tax do i charge", False), "tax": ("what tax do i charge", False),
    "discounts": ("any discounts running", False),
    "warehouses": ("show my warehouses", False),
    "staff": ("how many staff do i have", False),
    "stock movements": ("show recent stock movements", False),
    "activity": ("what is the recent activity", False),
}
_TOPIC_RE = "|".join(sorted((re.escape(k) for k in TOPICS), key=len, reverse=True))


def _clean(text):
    return " ".join(re.sub(r"[^\w\s]", " ", (text or "").lower()).split())


def period_of(text):
    match = _PERIOD_RE.search((text or "").lower())
    return match.group(0) if match else None


def _parse(message):
    """-> ("period", period) | ("topic", topic, period or None) | None for a short follow-up message."""
    words = _clean(message)
    if not words or len(words.split()) > MAX_WORDS:
        return None
    had_lead = _LEAD_RE.match(words) is not None
    rest = _LEAD_RE.sub("", words, count=1)
    if re.fullmatch(PERIOD, rest):
        return ("period", rest)
    topic = re.fullmatch(rf"({_TOPIC_RE})(?: ({PERIOD}))?", rest)
    if topic and had_lead:                       # a bare "refunds" is an ordinary question; "and refunds" continues
        return ("topic", topic.group(1), topic.group(2))
    return None


def is_followup(message):
    return _parse(message) is not None


def apply(previous, message):
    """The full question ``message`` stands for after ``previous``, or None."""
    parsed = _parse(message)
    if not parsed or not previous:
        return None
    base = (previous or "").strip().rstrip("?.! ")
    if parsed[0] == "period":
        new = parsed[1]
        return _PERIOD_RE.sub(new, base, count=1) if period_of(base) else f"{base} {new}"
    _kind, topic, period = parsed
    question, uses_period = TOPICS[topic]
    if not uses_period:
        return question
    period = period or period_of(base)
    return f"{question} {period}" if period else question


rewrite = apply                                   # earlier name, kept for callers/tests


def resolve_followup(business, user, message):
    """The full question a follow-up stands for, or None if ``message`` is not a follow-up / nothing to continue."""
    if not is_followup(message):
        return None
    from dashboard.models import AIChatHistory
    rows = list(AIChatHistory.objects.filter(business=business, user=user).order_by("-id")[:LOOK_BACK])
    effective = None
    for row in reversed(rows):                    # oldest first, so chains of follow-ups carry forward
        text = row.user_message
        if is_followup(text):
            effective = apply(effective, text) or effective
        else:
            effective = text
    return apply(effective, message)
