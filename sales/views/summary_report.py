"""Sales summary report (page and CSV)."""
import csv

from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.shortcuts import render
from django.utils import timezone

from accounts.csv_utils import safe_cell
from accounts.get_business import get_business

from .. import reports


def _data(request):
    business = get_business(request)
    first, last = reports.parse_range(request.GET.get("from"), request.GET.get("to"), timezone.localdate())
    return business, reports.build(business, first, last)


@login_required
def sales_summary(request):
    business, data = _data(request)
    return render(request, "sales/sales_summary.html", {"business": business, **data})


@login_required
def sales_summary_csv(request):
    business, data = _data(request)
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = f'attachment; filename="sales-summary-{data["first"]}-to-{data["last"]}.csv"'
    w = csv.writer(response)
    t = data["totals"]
    w.writerow(["Sales summary", data["first"], data["last"]])
    w.writerow(["Sales", t["sales"], "Subtotal", t["subtotal"], "Discount", t["discount"], "Tax", t["tax"], "Total", t["total"], "Profit", t["profit"]])
    w.writerow(["Gross profit", t["profit"], "Expenses", t["expenses"], "Net profit", t["net_profit"]])
    w.writerow([])
    w.writerow(["Expenses by category", "Amount"])
    for r in data["by_expense"]:
        w.writerow([safe_cell(r["name"]), r["amount"]])
    w.writerow([])
    w.writerow(["By tax", "Sales", "Taxable amount", "Tax collected"])
    for r in data["by_tax"]:
        w.writerow([safe_cell(r["name"]), r["sales"], r["base"], r["tax"]])
    w.writerow([])
    w.writerow(["By payment method", "Sales", "Total"])
    for r in data["by_method"]:
        w.writerow([safe_cell(r["name"]), r["sales"], r["total"]])
    w.writerow([])
    w.writerow(["By category", "Units", "Revenue", "Profit"])
    for r in data["by_category"]:
        w.writerow([safe_cell(r["name"]), r["units"], r["revenue"], r["profit"]])
    w.writerow([])
    w.writerow(["By day", "Sales", "Total"])
    for r in data["by_day"]:
        w.writerow([r["day"], r["sales"], r["total"]])
    return response
