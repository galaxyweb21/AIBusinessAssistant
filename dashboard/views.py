import logging
from decimal import Decimal
from django.contrib.auth.decorators import login_required
# from django.db.models import (
#     Sum,
#     F,
#     DecimalField,
#     ExpressionWrapper,
# )
from dashboard.text_utils import strip_emoji
from django.shortcuts import get_object_or_404, render, redirect
from django.urls import reverse

from accounts.rbac import can_see

from rest_framework.permissions import IsAuthenticated
from rest_framework.throttling import ScopedRateThrottle
from accounts.rbac import can_see
from rest_framework.response import Response
from rest_framework.views import APIView

from .utils import *
from accounts.models import StaffProfile
from dashboard.services.forecasting import *

from sales.utils import update_business_metrics

from dashboard.models import (
    BusinessAlert,
    AIRecommendation,
    AIChatHistory,
    AIMemory,
    ForecastLog,
)
from dashboard.services.alerts import compute_alerts, generate_business_alerts
from dashboard.services.ai.ai import analyze_with_ai
from accounts.get_business import get_business


def get_user_business(user):

    # OWNER ACCOUNT
    business = Business.objects.filter(
        owner=user
    ).first()

    if business:
        return business


    # STAFF ACCOUNT
    staff = StaffProfile.objects.filter(
        staff=user
    ).select_related(
        "business"
    ).first()

    if staff:
        return staff.business


    return None

# =========================================
# API DASHBOARD
# =========================================


class DashboardAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        business = get_business(request)

        if not business:
            return Response({
                "error": "No business assigned"
            }, status=404)

        # 🔥 FORCE UPDATE BEFORE READ (IMPORTANT)
        update_business_metrics(business)

        data = get_dashboard_data(business)

        # Profit is management data: redact it for roles that may not see profit analytics
        # (only when RBAC_MODE=enforce; otherwise behaviour is unchanged).
        if not can_see(request.user, "profit-analytics"):
            data = dict(data)
            data["total_profit"] = 0

        return Response(data)


class InventoryModalAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):

        business = get_business(request)

        if not business:
            return Response({
                "error": "No business assigned"
            }, status=404)

        stock_type = request.GET.get("type")

        qs = Inventory.objects.filter(business=business)

        if stock_type == "low":
            qs = qs.filter(stock_quantity__gt=0, stock_quantity__lte=5)

        elif stock_type == "out":
            qs = qs.filter(stock_quantity__lte=0)

        data = []

        may_restock = can_see(request.user, "restock_inventory")
        for item in qs.order_by("stock_quantity", "product_name"):
            data.append({
                "id": item.id,
                "restock_url": reverse("restock_inventory", args=[item.id]) if may_restock else "",
                "unit": getattr(item, "unit", "") or "",
                "reorder_quantity": item.reorder_quantity,
                "product_name": item.product_name,
                "stock_quantity": item.stock_quantity,

                # 🔥 NEW: status for colors
                "status": (
                    "out" if item.stock_quantity <= 0 else
                    "low" if item.stock_quantity <= 5 else
                    "ok"
                )
            })

        return Response(data)

# =========================================
# DASHBOARD VIEW
# =========================================


@login_required
def index(request):

    business = get_business(request)

    if not business:
        return render(
            request,
            "dashboard/index.html",
            {
                "error": "No business assigned to your account."
            }
        )

    dashboard_data = get_dashboard_data(
        business
    )

    ai_insights = AIRecommendation.objects.filter(
        business=business
    )[:6]

    context = {

        **dashboard_data,
        "business": business,
        "ai_insights": ai_insights,
        "title": "Dashboard",

        "today": timezone.now(),
    }

    from accounts.rbac import user_may_access
    if user_may_access(request.user, "debtors"):
        from sales import debt
        rows = debt.debtors(business)
        now = timezone.now()
        context["debtors_card"] = {
            "count": len(rows), "total": sum((r["owed"] for r in rows), Decimal("0.00")),
            "over_30": sum((r["owed"] for r in rows if r["since"] and (now - r["since"]).days > 30), Decimal("0.00")),
            "top": rows[:5],
        }

    # "Ask about this page" links open the chat with a ready-made question (looked up by key, never free text)
    from dashboard.ask_ai import prompt_for
    if user_may_access(request.user, "ai-chat"):
        context["ask_prompt"] = prompt_for(request.GET.get("ask", ""), user_may_access(request.user, "ai-insights"))

    return render(
        request,
        "dashboard/index.html",
        context
    )


@login_required
def mark_ai_read(request, pk):

    business = get_business(request)

    if not business:
        return redirect("index")

    insight = get_object_or_404(
        AIRecommendation,
        id=pk,
        business=business
    )

    insight.is_read = True
    insight.save()

    return redirect('index')


class SalesChartAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        period = request.GET.get("period", "7days")

        business = get_business(request)

        if not business:
            return Response({
                "labels": [],
                "data": [],
                "message": "No business found"
            })

        data = get_sales_chart_data(business, period)
        return Response(data)


class TopProductsAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        period = request.GET.get("period", "7days")

        business = get_business(request)

        if not business:
            return Response({
                "labels": [],
                "data": [],
                "revenue": []
            })

        data = get_top_products(business, period)
        return Response(data)


class AIInsightsAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):

        business = get_business(request)

        if not business:

            print("NO BUSINESS FOUND")

            return Response({
                "insights":[]
            })

        insights = get_ai_insights(
            business
        )
        #
        # print("\n========== AI RESPONSE ==========")
        # print(type(insights))
        # print(insights)
        # print("=================================\n")

        return Response({
            "insights": insights
        })


class ProfitAnalyticsAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        period = request.GET.get("period", "7days")

        business = get_business(request)

        if not business:
            return Response({
                "labels": [],
                "revenue": [],
                "cost": [],
                "profit": [],
                "margin": 0
            })

        data = get_profit_analytics(business, period)
        return Response(data)


class AIChatAPIView(APIView):
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "ai_chat"

    def post(self, request):

        user = request.user

        business = get_business(request)

        if not business:
            return Response({
                "error": "No business assigned"
            }, status=404)

        raw_message = request.data.get("message", "")
        message = raw_message.strip() if isinstance(raw_message, str) else ""
        if not message:
            return Response({"error": "Please enter a message."}, status=400)
        if len(message) > 4000:
            return Response({"error": "Please keep messages under 4,000 characters."}, status=400)

        try:

            reply = analyze_with_ai(

                business=business,
                user_message=message,
                user=user

            )

            return Response({

                "reply": strip_emoji(reply),
                "source": getattr(reply, "source", "ai"),

            })

        except Exception as e:

            import logging
            logging.getLogger(__name__).exception("AI chat request failed")
            return Response({"error": "AI processing failed. Please try again."}, status=500)


# ============================================
# CHAT HISTORY API
# ============================================

class AIChatHistoryAPIView(APIView):

    permission_classes = [IsAuthenticated]

    def get(self, request):

        business = get_business(request)

        if not business:

            return Response([])

        chats = AIChatHistory.objects.filter(

            business=business,
            user=request.user

        ).order_by('-created_at')[:50]

        data = []

        for chat in chats:

            data.append({

                "id": chat.id,

                "message": chat.user_message,

                "reply": strip_emoji(chat.ai_response),

                "created_at": chat.created_at.strftime(
                    "%d %b %Y %I:%M %p"
                )

            })

        return Response(data)

    def delete(self, request):
        business = get_business(request)
        if not business:
            return Response({"deleted": 0})
        deleted, _ = AIChatHistory.objects.filter(
            business=business, user=request.user
        ).delete()
        return Response({"deleted": deleted})


class BusinessAlertsAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):

        business = get_business(request)

        if not business:
            return Response({"alerts": []})

        # Refresh the saved alerts (best effort), then show them; if the saved copy cannot be used for any reason the
        # alerts are worked out on the spot, so this widget never turns a database hiccup into an error page.
        data = []
        if generate_business_alerts(business):
            try:
                for alert in BusinessAlert.objects.filter(business=business)[:10]:
                    data.append({
                        "title": alert.title,
                        "message": alert.message,
                        "type": alert.alert_type,
                        "created_at": timezone.localtime(alert.created_at).strftime('%d %b %Y %I:%M %p')
                    })
            except Exception:  # noqa: BLE001
                logging.getLogger(__name__).exception("Saved business alerts could not be read")
                data = []
        if not data:
            try:
                stamp = timezone.localtime().strftime('%d %b %Y %I:%M %p')
                data = [{"title": t, "message": m, "type": a, "created_at": stamp}
                        for t, m, a in compute_alerts(business)][:10]
            except Exception:  # noqa: BLE001
                logging.getLogger(__name__).exception("Business alerts could not be worked out")

        return Response({
            "alerts": data
        })


class SalesForecastAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):

        business = get_business(request)

        if not business:
            return Response({
                "expected_revenue": 0,
                "prediction": "No business found",
                "confidence": 0
            })

        data = generate_sales_forecast(business)
        print("FORECAST RAW OUTPUT:", data)

        # 🔥 SAFETY FALLBACK (prevents GH¢0 issue)
        if not data:
            return Response({
                "expected_revenue": 0,
                "prediction": "No sales data available",
                "confidence": 0
            })

        return Response(data)


class InventoryForecastAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):

        business = get_business(request)

        if not business:
            return Response([])

        data = generate_inventory_forecast(business)

        return Response(data or [])


class BusinessRiskAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):

        business = get_business(request)

        if not business:
            return Response([])

        data = generate_business_risks(business)

        return Response(data)
