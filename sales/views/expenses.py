"""Expenses: money spent that is not stock (rent, wages, transport...). They come off profit on the sales summary and,
when paid in cash from the drawer, off what the till should hold."""
import csv
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.contenttypes.models import ContentType
from django.core.paginator import Paginator
from django.db.models import Q, Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.csv_utils import safe_cell
from accounts.get_business import get_business
from accounts.models import AuditLog

from .. import reports
from ..forms import ExpenseForm
from ..models import Expense, ExpenseCategory
from .common import _get_client_ip

DEFAULT_CATEGORIES = ("Rent", "Salaries and wages", "Utilities", "Transport", "Supplies", "Marketing", "Repairs", "Other")


def _ensure_categories(business):
    if not ExpenseCategory.objects.filter(business=business).exists():
        ExpenseCategory.objects.bulk_create([ExpenseCategory(business=business, name=n) for n in DEFAULT_CATEGORIES])


def _filtered(request, business):
    first, last = reports.parse_range(request.GET.get("from"), request.GET.get("to"), timezone.localdate())
    rows = Expense.objects.filter(business=business, date__gte=first, date__lte=last).select_related("category")
    category = request.GET.get("category") or ""
    if category.isdigit():
        rows = rows.filter(category_id=int(category))
    search = (request.GET.get("search") or "").strip()
    if search:
        rows = rows.filter(Q(description__icontains=search) | Q(reference__icontains=search) | Q(note__icontains=search))
    return first, last, category, search, rows


@login_required
def expense_list(request):
    business = get_business(request)
    _ensure_categories(business)
    first, last, category, search, rows = _filtered(request, business)
    total = rows.aggregate(t=Sum("amount"))["t"] or Decimal("0.00")
    by_category = list(rows.values("category__name").annotate(total=Sum("amount")).order_by("-total"))
    page = Paginator(rows, 20).get_page(request.GET.get("page"))
    return render(request, "sales/expense_list.html", {
        "business": business, "title": "Expenses", "expenses": page, "page_obj": page, "total": total,
        "by_category": by_category, "first": first, "last": last, "category": category, "search": search,
        "categories": ExpenseCategory.objects.filter(business=business),
    })


@login_required
def expense_csv(request):
    business = get_business(request)
    first, last, _category, _search, rows = _filtered(request, business)
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = f'attachment; filename="expenses-{first}-to-{last}.csv"'
    w = csv.writer(response)
    w.writerow(["Date", "Description", "Category", "Amount", "Paid by", "From the till", "Reference", "Note"])
    for e in rows:
        w.writerow([e.date, safe_cell(e.description), safe_cell(e.category.name if e.category else ""), e.amount,
                    e.payment_method, "yes" if e.from_till else "no", safe_cell(e.reference), safe_cell(e.note)])
    return response


def _save(request, business, instance=None):
    form = ExpenseForm(request.POST or None, instance=instance, business=business)
    if request.method == "POST" and form.is_valid():
        expense = form.save(commit=False)
        expense.business = business
        if instance is None:
            expense.created_by = request.user
        expense.save()
        AuditLog.objects.create(
            user=request.user, action="Expense Updated" if instance else "Expense Added",
            description=f"{request.user.username} {'updated' if instance else 'recorded'} expense '{expense.description}' "
                        f"({expense.amount}, {expense.payment_method}{', from the till' if expense.from_till else ''}).",
            content_type=ContentType.objects.get_for_model(Expense), object_id=expense.id, ip_address=_get_client_ip(request))
        messages.success(request, "Expense saved.")
        return None, redirect("expense_list")
    return form, None


@login_required
def expense_create(request):
    business = get_business(request)
    _ensure_categories(business)
    form, done = _save(request, business)
    return done or render(request, "sales/expense_form.html", {"form": form, "business": business, "title": "Add expense"})


@login_required
def expense_update(request, pk):
    business = get_business(request)
    expense = get_object_or_404(Expense, pk=pk, business=business)
    form, done = _save(request, business, expense)
    return done or render(request, "sales/expense_form.html", {"form": form, "business": business, "title": "Edit expense",
                                                                "expense": expense})


@login_required
@require_POST
def expense_delete(request, pk):
    business = get_business(request)
    expense = get_object_or_404(Expense, pk=pk, business=business)
    AuditLog.objects.create(
        user=request.user, action="Expense Deleted",
        description=f"{request.user.username} deleted expense '{expense.description}' ({expense.amount}, {expense.date}).",
        content_type=ContentType.objects.get_for_model(Expense), object_id=expense.id, ip_address=_get_client_ip(request))
    expense.delete()
    messages.success(request, "Expense deleted.")
    return redirect("expense_list")
