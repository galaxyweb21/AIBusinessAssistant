"""Views package: split by feature. Every previous name stays importable from here."""
from .history import (  # noqa: F401
    get_inventory_history_queryset,
    HISTORY_TABS,
    VALID_HISTORY_TABS,
    inventory_history,
    export_inventory_history_csv,
    export_inventory_history_pdf,
)
from .expiry import (  # noqa: F401
    _get_expiry_queryset,
    expiry_dashboard,
    add_batch,
    dispose_batch,
    export_expiry_csv,
)
from .intelligence import (  # noqa: F401
    _sales_window_stats,
    product_intelligence,
)
from .labels import (  # noqa: F401
    label_select,
    label_print,
    template_list,
    template_create,
    template_edit,
    template_delete,
)
from .warehouses import (  # noqa: F401
    get_or_create_default_warehouse,
    _seed_warehouse_stock,
    warehouse_list,
    warehouse_create,
    warehouse_edit,
    warehouse_delete,
    product_warehouse_stock,
    transfer_list,
    transfer_create,
    transfer_detail,
    transfer_dispatch,
    transfer_receive,
    transfer_cancel,
)
from .purchasing import (  # noqa: F401
    supplier_list,
    create_supplier,
    update_supplier,
    delete_supplier,
    _generate_purchase_reference,
    _generate_po_reference,
    _generate_grn_reference,
    create_purchase,
    purchase_list,
    view_purchase,
    post_purchase,
    create_purchase_order,
    purchase_order_list,
    view_purchase_order,
    create_goods_receipt,
    goods_receipt_list,
    view_goods_receipt,
    supplier_detail,
    supplier_payment,
    supplier_payment_history,
    pending_po_count_api,
    low_stock_count_api,
)
from .products import (  # noqa: F401
    get_client_ip,
    generate_sku,
    generate_barcode,
    generate_qr,
    TRACKED_FIELDS,
    _snapshot_inventory,
    _diff_inventory,
    inventory,
    update_inventory,
    delete_inventory,
    view_inventory,
    restock_inventory,
    damaged_inventory,
)
from .aliases import (  # noqa: F401
    product_aliases,
    delete_product_alias,
)
from .stocktake import (  # noqa: F401
    stocktake_list,
    stocktake_count,
    stocktake_review,
    stocktake_cancel,
    stocktake_csv,
)
