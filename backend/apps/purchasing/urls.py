from django.urls import path

from . import central, views

urlpatterns = [
    path("invoices/", views.invoices, name="purchasing-invoices"),
    path("invoices/<int:pk>/", views.invoice_detail, name="purchasing-invoice"),
    path("invoices/<int:pk>/xml/", views.invoice_xml, name="purchasing-invoice-xml"),
    path("invoices/<int:pk>/<str:verb>/", views.invoice_action, name="purchasing-invoice-action"),
    path("items/<int:pk>/", views.invoice_item, name="purchasing-item"),
    path("receipts/<int:pk>/reverse/", views.receipt_reverse, name="purchasing-receipt-reverse"),
    path("sku-search/", views.sku_search, name="purchasing-sku-search"),
    path("suppliers/", views.suppliers, name="purchasing-suppliers"),
    path("suppliers/<int:pk>/", views.supplier_detail, name="purchasing-supplier"),
    path("supplier-links/<int:pk>/", views.supplier_link, name="purchasing-supplier-link"),
    path("payables/", views.payables, name="purchasing-payables"),
    path("payables/<int:pk>/<str:verb>/", views.payable_action, name="purchasing-payable-action"),
    path("consumption/", central.consumption, name="purchasing-consumption"),
    path("consumption-rules/", central.consumption_rules, name="purchasing-consumption-rules"),
    path("consumption-rules/<int:pk>/", central.consumption_rule, name="purchasing-consumption-rule"),
    path("central/", central.overview, name="purchasing-central"),
    path("central/breakdown/", central.breakdown, name="purchasing-central-breakdown"),
    path("central/sku/<int:pk>/", central.sku_history, name="purchasing-central-sku"),
    path("central/suppliers/", central.suppliers_report, name="purchasing-central-suppliers"),
    path("central/boxes/", central.boxes_report, name="purchasing-central-boxes"),
    path("central/valuation/", central.valuation, name="purchasing-central-valuation"),
    path("central/supplies/", central.supplies, name="purchasing-central-supplies"),
    path("central/alerts/", central.alerts, name="purchasing-central-alerts"),
    path("central/export/", central.export, name="purchasing-central-export"),
]
