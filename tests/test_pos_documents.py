"""Receipt / pro-forma open in their own tab; the POS page reloads fresh."""
from django.test import TestCase
from django.urls import reverse

from sales.models import Sale

from .helpers import PASSWORD, make_product, make_tenant


class PostSaleRedirectTests(TestCase):
    def setUp(self):
        self.user, self.business = make_tenant("alpha")
        self.product = make_product(self.business, "Soap", stock=10, price="10.00")
        self.client.login(username=self.user.username, password=PASSWORD)
        self.url = reverse("sales")

    def _payload(self, sale_type, product_id=None, qty="2"):
        return {
            "payment_method": "Cash",
            "amount_paid": "50.00",
            "sale_type": sale_type,
            "product_id": [str(product_id or self.product.pk)],
            "quantity": [qty],
        }

    def test_completed_sale_redirects_to_pos_and_queues_receipt(self):
        response = self.client.post(self.url, self._payload("Completed"))
        self.assertRedirects(response, self.url, fetch_redirect_response=False)
        sale = Sale.objects.get(business=self.business)
        self.assertEqual(self.client.session["pos_open_document"], reverse("pos_receipt", args=[sale.pk]))
        page = self.client.get(self.url)
        self.assertContains(page, reverse("pos_receipt", args=[sale.pk]))

    def test_proforma_sale_redirects_to_pos_and_queues_invoice(self):
        response = self.client.post(self.url, self._payload("Proforma"))
        self.assertRedirects(response, self.url, fetch_redirect_response=False)
        sale = Sale.objects.get(business=self.business)
        self.assertEqual(sale.status, "Proforma")
        self.assertEqual(self.client.session["pos_open_document"], reverse("proforma_invoice", args=[sale.pk]))

    def test_failed_sale_queues_nothing(self):
        response = self.client.post(self.url, self._payload("Completed", qty="999"))
        self.assertRedirects(response, self.url, fetch_redirect_response=False)
        self.assertNotIn("pos_open_document", self.client.session)
        self.assertFalse(Sale.objects.filter(business=self.business).exists())

    def test_get_without_pending_document_has_no_hook(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'id="posOpenDocument"')

    def test_pending_receipt_is_embedded_once_then_cleared(self):
        session = self.client.session
        session["pos_open_document"] = "/sales/receipt/7/"
        session.save()
        first = self.client.get(self.url)
        self.assertContains(first, 'id="posOpenDocument"')
        self.assertContains(first, "/sales/receipt/7/")
        second = self.client.get(self.url)
        self.assertNotContains(second, 'id="posOpenDocument"')

    def test_receipt_and_proforma_pages_still_render_directly(self):
        sale = Sale.objects.create(business=self.business, total=10, subtotal=10, amount_paid=10, status="Completed", receipt_number="T-1")
        self.assertEqual(self.client.get(reverse("pos_receipt", args=[sale.pk])).status_code, 200)
        pro = Sale.objects.create(business=self.business, total=10, subtotal=10, status="Proforma", receipt_number="T-2")
        self.assertEqual(self.client.get(reverse("proforma_invoice", args=[pro.pk])).status_code, 200)


class ReceiptNumberTests(TestCase):
    def test_many_sales_in_same_second_get_unique_numbers(self):
        from unittest import mock
        from django.utils import timezone
        _, business = make_tenant("alpha")
        _, other = make_tenant("beta")
        frozen = timezone.now()
        with mock.patch("sales.models.now", return_value=frozen):
            numbers = [Sale.objects.create(business=b, total=1).receipt_number for b in (business, other) for _ in range(20)]
        self.assertEqual(len(set(numbers)), 40)
        self.assertTrue(all(n.startswith("RCPT-") and len(n) <= 30 for n in numbers))

    def test_explicit_receipt_number_is_kept(self):
        _, business = make_tenant("alpha")
        self.assertEqual(Sale.objects.create(business=business, total=1, receipt_number="KEEP-1").receipt_number, "KEEP-1")
