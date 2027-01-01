"""Views package: split by feature. Every previous name stays importable from here."""
from .common import (  # noqa: F401
    InsufficientStockError,
    _get_client_ip,
    _parse_decimal,
    _resolve_tax_for_sale,
    _resolve_discount_for_sale,
    barcode_lookup,
)
from .taxes_discounts import (  # noqa: F401
    tax_list,
    tax,
    update_tax,
    delete_tax,
    discount_list,
    discount,
    update_discount,
    delete_discount,
)
from .pos import (  # noqa: F401
    sales,
    update_sales,
    refund_sale,
    view_sales,
    sales_quote,
)
from .customers import (  # noqa: F401
    customers,
    check_or_create_customer,
    update_customer,
    delete_customer,
    customers_purchase,
)
from .documents import (  # noqa: F401
    pos_receipt,
    proforma_invoice,
    sale_detail_api,
    sale_pdf_view,
    sales_report_pdf,
)

from .till import (  # noqa: F401
    till_close,
    till_closing_detail,
    till_closing_list,
    till_closing_csv,
)

from .summary_report import sales_summary, sales_summary_csv  # noqa: F401

from .expenses import expense_list, expense_csv, expense_create, expense_update, expense_delete  # noqa: F401

from .debtors import (  # noqa: F401
    customer_credit_limit,
    customer_statement,
    debtors,
    debtors_csv,
    debtor_remind,
    debtors_remind_all,
    debtor_reminder_settings,
    payment_create,
    payment_delete,
    payment_receipt,
)
