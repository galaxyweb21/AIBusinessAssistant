"""Follow-up questions that only change the period ("and last month?")."""
import datetime
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from dashboard.models import AIChatHistory
from dashboard.services.ai.ai import analyze_with_ai
from dashboard.services.ai.followup import is_followup, resolve_followup, rewrite
from sales.models import Sale

from .helpers import make_tenant


class FollowupParsingTests(TestCase):
    def test_what_counts_as_a_followup(self):
        for text in ("and last month?", "What about yesterday", "how about this week?", "last week", "and for this year", "same for today?"):
            self.assertTrue(is_followup(text), text)
        for text in ("what is my profit last month", "show low stock", "how do I make a sale today", "and",
                     "and last month for all customers please show me everything", "", "tell me about last month's customers"):
            self.assertFalse(is_followup(text), text)

    def test_rewrite_replaces_or_adds_the_period(self):
        self.assertEqual(rewrite("What is my profit today?", "and last month?"), "What is my profit last month")
        self.assertEqual(rewrite("sales by payment method", "this week"), "sales by payment method this week")
        self.assertEqual(rewrite("any refunds this month", "what about yesterday"), "any refunds yesterday")

    def test_topic_followups_need_a_lead_in_and_keep_the_period_only_where_it_matters(self):
        self.assertEqual(rewrite("what is my profit last month", "and refunds?"), "how many refunds last month")
        self.assertEqual(rewrite("sales today", "what about profit this week"), "what is my profit this week")
        self.assertEqual(rewrite("sales last week", "and payment methods?"), "sales by payment method last week")
        self.assertEqual(rewrite("what is my profit last month", "and suppliers?"), "list my suppliers")
        self.assertEqual(rewrite("sales today", "and who are my"), None)
        self.assertFalse(is_followup("refunds"))               # without a lead-in it is an ordinary question
        self.assertFalse(is_followup("and"))
        self.assertTrue(is_followup("and top customers?"))


class FollowupAnswerTests(TestCase):
    def setUp(self):
        self.owner, self.biz = make_tenant("fol")
        self.other_owner, self.other = make_tenant("folb")
        s = Sale.objects.create(business=self.biz, status="Completed", total=Decimal("40.00"), payment_method="Cash")
        Sale.objects.filter(pk=s.pk).update(created_at=timezone.now() - datetime.timedelta(days=40))
        Sale.objects.create(business=self.biz, status="Completed", total=Decimal("9.00"), payment_method="Cash")

    def test_followup_continues_the_previous_question(self):
        first = analyze_with_ai(self.biz, "what are my sales today", self.owner)
        self.assertIn("GH¢9.00", first)
        again = analyze_with_ai(self.biz, "and last month?", self.owner)
        self.assertIn("Taking that as: what are my sales last month", again)
        self.assertIn("Last month", again)
        self.assertEqual(again.source, "records")
        # the history keeps what the user typed, and a second follow-up still continues the original question
        self.assertTrue(AIChatHistory.objects.filter(user=self.owner, user_message="and last month?").exists())
        third = analyze_with_ai(self.biz, "what about this year", self.owner)
        self.assertIn("Taking that as: what are my sales this year", third)

    def test_topic_followup_and_chains(self):
        analyze_with_ai(self.biz, "what are my sales last month", self.owner)
        refunds = analyze_with_ai(self.biz, "and refunds?", self.owner)
        self.assertIn("Taking that as: how many refunds last month", refunds)
        self.assertEqual(refunds.source, "records")
        # a period follow-up after a topic follow-up still knows the topic
        week = analyze_with_ai(self.biz, "what about this week", self.owner)
        self.assertIn("Taking that as: how many refunds this week", week)

    def test_nothing_to_continue_means_it_is_treated_as_an_ordinary_message(self):
        self.assertIsNone(resolve_followup(self.biz, self.owner, "and last month?"))

    def test_history_of_another_user_or_business_is_never_used(self):
        analyze_with_ai(self.other, "what are my sales today", self.other_owner)
        self.assertIsNone(resolve_followup(self.biz, self.owner, "and last month?"))
        self.assertIsNone(resolve_followup(self.other, self.owner, "and last month?"))

    def test_cashier_cannot_use_a_followup_to_reach_a_manager_answer(self):
        from .test_rbac import add_staff
        cashier = add_staff(self.biz, "Cashier", "folcash")
        analyze_with_ai(self.biz, "how many customers do I have", cashier)
        AIChatHistory.objects.create(business=self.biz, user=cashier, user_message="what are my sales today", ai_response="x")
        reply = analyze_with_ai(self.biz, "and last month?", cashier)
        self.assertEqual(reply.source, "restricted")
        self.assertNotIn("GH¢", reply)
