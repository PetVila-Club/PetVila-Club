from django.urls import include, path
from rest_framework.routers import DefaultRouter

from apps.notifications import admin_api as emails

from . import operations, team, views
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
    path("shipments/<int:pk>/<str:verb>/", views.shipment_action, name="admin-shipment-action"),
    path("subscriptions/", views.subscriptions_list, name="admin-subscriptions"),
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
