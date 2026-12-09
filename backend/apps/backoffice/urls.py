from django.urls import include, path
from rest_framework.routers import DefaultRouter

from apps.notifications import admin_api as emails

from . import api_keys, billing, customers, fulfillment, operations, recurring, settings_admin, shipping_admin, team, views
from .auth import AdminLoginView, AdminRefreshView

router = DefaultRouter()
router.register("costs", views.CostItemViewSet, basename="admin-cost")
router.register("campaigns", views.CampaignViewSet, basename="admin-campaign")
router.register("coupons", views.CouponViewSet, basename="admin-coupon")
router.register("scenarios", views.ScenarioViewSet, basename="admin-scenario")
router.register("products", views.ProductAdminViewSet, basename="admin-product")
router.register("skus", views.SKUAdminViewSet, basename="admin-sku")
router.register("plans", views.PlanAdminViewSet, basename="admin-plan")

urlpatterns = [
    path("auth/login/", AdminLoginView.as_view(), name="admin-login"),
    path("auth/refresh/", AdminRefreshView.as_view(), name="admin-refresh"),
    path("me/", views.me, name="admin-me"),
    path("team/", team.team, name="admin-team"),
    path("team/<int:pk>/", team.team_member, name="admin-team-member"),
    path("api-keys/", api_keys.api_keys, name="admin-api-keys"),
    path("api-keys/<int:pk>/revoke/", api_keys.api_key_revoke, name="admin-api-key-revoke"),
    path("change-requests/", api_keys.change_requests, name="admin-change-requests"),
    path("change-requests/<int:pk>/", api_keys.change_request_detail, name="admin-change-request"),
    path("change-requests/<int:pk>/<str:verb>/", api_keys.change_request_decide, name="admin-change-request-decide"),
    path("team/<int:pk>/reset-password/", team.team_reset_password, name="admin-team-reset"),
    path("dashboard/", views.dashboard, name="admin-dashboard"),
    path("finance/result/", views.finance_result, name="admin-finance-result"),
    path("finance/series/", views.finance_series, name="admin-finance-series"),
    path("finance/plans/", views.plan_economics, name="admin-plan-economics"),
    path("projection/defaults/", views.projection_defaults, name="admin-projection-defaults"),
    path("lookups/", views.lookups, name="admin-lookups"),
    path("offers/<int:pk>/<str:verb>/", views.offer_action, name="admin-offer-action"),
    path("compositions/<int:pk>/<str:verb>/", views.composition_action, name="admin-composition-action"),
    path("boards/orders/", views.board_orders, name="admin-board-orders"),
    path("boards/curation/", views.board_curation, name="admin-board-curation"),
    path("boards/shipping/", views.board_shipping, name="admin-board-shipping"),
    path("orders/<int:pk>/", operations.order_detail, name="admin-order-detail"),
    path("shipments/<int:pk>/", operations.shipment_detail, name="admin-shipment-detail"),
    path("orders/<int:pk>/cancel/", views.order_cancel, name="admin-order-cancel"),
    path("kits/<int:pk>/<str:verb>/", views.kit_action, name="admin-kit-action"),
    path("shipments/<int:pk>/shipping-options/", shipping_admin.shipment_shipping_options, name="admin-shipment-options"),
    path("shipments/<int:pk>/<str:verb>/", views.shipment_action, name="admin-shipment-action"),
    path("subscriptions/", views.subscriptions_list, name="admin-subscriptions"),
    path("subscriptions/<int:pk>/", billing.subscription_detail, name="admin-subscription-detail"),
    path("subscriptions/<int:pk>/<str:verb>/", billing.subscription_action, name="admin-subscription-action"),
    path("cycles/<int:pk>/generate-kit/", billing.cycle_generate_kit, name="admin-cycle-generate-kit"),
    path("customers/", customers.customers_list, name="admin-customers"),
    path("customers/<int:pk>/", customers.customer_detail, name="admin-customer-detail"),
    path("customers/<int:pk>/credit/", customers.customer_credit, name="admin-customer-credit"),
    path("tickets/", customers.tickets_list, name="admin-tickets"),
    path("tickets/<int:pk>/", customers.ticket_detail, name="admin-ticket-detail"),
    path("tickets/<int:pk>/reply/", customers.ticket_reply, name="admin-ticket-reply"),
    path("reviews/", customers.reviews_list, name="admin-reviews"),
    path("reviews/<int:pk>/", customers.review_detail, name="admin-review-detail"),
    path("stock/", fulfillment.stock_levels, name="admin-stock"),
    path("stock/<int:sku_id>/<str:verb>/", fulfillment.stock_action, name="admin-stock-action"),
    path("lots/", fulfillment.lots_list, name="admin-lots"),
    path("lots/<int:pk>/", fulfillment.lot_detail, name="admin-lot-detail"),
    path("stock-movements/", fulfillment.stock_movements, name="admin-stock-movements"),
    path("incidents/", fulfillment.incidents_list, name="admin-incidents"),
    path("incidents/<int:pk>/<str:verb>/", fulfillment.incident_action, name="admin-incident-action"),
    path("fiscal/<int:pk>/", fulfillment.fiscal_detail, name="admin-fiscal-detail"),
    path("kits/<int:pk>/", fulfillment.kit_detail, name="admin-kit-detail"),
    path("kit-lines/<int:pk>/swap/", fulfillment.kit_line_swap, name="admin-kit-line-swap"),
    path("recurring-food/", recurring.recurring_food, name="admin-recurring-food"),
    path("settings/", settings_admin.settings_list, name="admin-settings"),
    path("settings/<slug:key>/", settings_admin.setting_detail, name="admin-setting-detail"),
    path("alerts/manage/", settings_admin.alerts_admin, name="admin-alerts-manage"),
    path("alerts/<int:pk>/", settings_admin.alert_detail, name="admin-alert-detail"),
    path("audit/", settings_admin.audit_log, name="admin-audit"),
    path("integrations/", settings_admin.integrations, name="admin-integrations"),
    path("integrations/melhorenvio/", shipping_admin.melhorenvio_status, name="admin-melhorenvio"),
    path("integrations/melhorenvio/connect/", shipping_admin.melhorenvio_connect, name="admin-melhorenvio-connect"),
    path("integrations/melhorenvio/disconnect/", shipping_admin.melhorenvio_disconnect, name="admin-melhorenvio-disconnect"),
    path("taxonomy/", settings_admin.taxonomy, name="admin-taxonomy"),
    path("taxonomy/<str:kind>/", settings_admin.taxonomy_item, name="admin-taxonomy-create"),
    path("taxonomy/<str:kind>/<int:pk>/", settings_admin.taxonomy_item, name="admin-taxonomy-item"),
    path("shipping-zones/", settings_admin.shipping_zones, name="admin-shipping-zones"),
    path("shipping-zones/<int:pk>/", settings_admin.shipping_zone_detail, name="admin-shipping-zone"),
    path("composition-slots/<int:pk>/", settings_admin.composition_slots, name="admin-composition-slots"),
    path("payments/", billing.payments_list, name="admin-payments"),
    path("payments/<int:pk>/", billing.payment_detail, name="admin-payment-detail"),
    path("payments/<int:pk>/refund/", billing.payment_refund, name="admin-payment-refund"),
    path("payment-events/", billing.payment_events, name="admin-payment-events"),
    path("payment-events/<int:pk>/reprocess/", billing.payment_event_reprocess, name="admin-payment-event-reprocess"),
    path("alerts/", views.alerts_list, name="admin-alerts"),
    path("emails/", emails.emails, name="admin-emails"),
    path("emails/templates/", emails.templates, name="admin-email-templates"),
    path("emails/templates/<str:kind>/", emails.template_detail, name="admin-email-template"),
    path("emails/templates/<str:kind>/preview/", emails.template_preview, name="admin-email-template-preview"),
    path("emails/templates/<str:kind>/test/", emails.template_test, name="admin-email-template-test"),
    path("emails/<int:pk>/", emails.email_detail, name="admin-email-detail"),
    path("emails/<int:pk>/resend/", emails.email_resend, name="admin-email-resend"),
    path("", include(router.urls)),
]
