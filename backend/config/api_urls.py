from django.urls import include, path
from rest_framework.routers import DefaultRouter

from apps.accounts.views import (AddressViewSet, ForgotPasswordView, LoginView, MeView, RefreshView, RegisterView,
                                 ResetPasswordView, ConfirmEmailView, ResendConfirmationView,
                                 CheckoutAccountView, SetPasswordView)
from apps.backoffice.banners import public_banners, public_home_hero, public_promo_menu
from apps.backoffice.club_advantage import public_club_advantage
from apps.community.me_views import MuralLikeView, MyMediaViewSet, mural
from apps.community.views import store_media
from apps.backoffice.settings_admin import public_contacts
from apps.catalog.views import CategoryViewSet, ProductViewSet, StoreDepartmentViewSet, TagViewSet, store_search
from apps.core.ops import export_view, metrics_view
from apps.fiscal.views import focusnfe_webhook
from apps.marketing import views as marketing
from apps.logistics.views import DeliveryViewSet, melhorenvio_callback, melhorenvio_webhook
from apps.orders.views import OrderViewSet, checkout, quote
from apps.payments.views import MyPaymentViewSet, asaas_webhook, simulate_payment
from apps.pets.views import DogViewSet
from apps.plans.views import PlanViewSet
from apps.reviews.views import submit_review
from apps.subscriptions.views import (
    SubscriptionViewSet,
    contract_food_view,
    club_status_view,
    club_coupon_view,
    contract_kit_view,
    delivery_days_view,
    quote_food_view,
    subscription_shipping_view,
)
from apps.support.views import TicketViewSet
from apps.tracking import views as tracking
from apps.visits.views import visit as site_visit

router = DefaultRouter()
router.register("catalog/categories", CategoryViewSet, basename="category")
router.register("catalog/departments", StoreDepartmentViewSet, basename="department")
router.register("catalog/tags", TagViewSet, basename="tag")
router.register("catalog/products", ProductViewSet, basename="product")
router.register("plans", PlanViewSet, basename="plan")
router.register("me/addresses", AddressViewSet, basename="address")
router.register("me/dogs", DogViewSet, basename="dog")
router.register("me/orders", OrderViewSet, basename="order")
router.register("me/subscriptions", SubscriptionViewSet, basename="subscription")
router.register("me/deliveries", DeliveryViewSet, basename="delivery")
router.register("me/payments", MyPaymentViewSet, basename="payment")
router.register("me/tickets", TicketViewSet, basename="ticket")
router.register("me/community/photos", MyMediaViewSet, basename="my-community-media")
router.register("community/mural", MuralLikeView, basename="community-mural")

urlpatterns = [
    path("auth/register/", RegisterView.as_view(), name="register"),
    path("auth/email/confirm/", ConfirmEmailView.as_view()),
    path("auth/email/resend/", ResendConfirmationView.as_view()),
    path("auth/login/", LoginView.as_view(), name="login"),
    path("auth/refresh/", RefreshView.as_view(), name="refresh"),
    path("auth/password/forgot/", ForgotPasswordView.as_view(), name="password-forgot"),
    path("auth/password/reset/", ResetPasswordView.as_view(), name="password-reset"),
    path("auth/checkout-account/", CheckoutAccountView.as_view(), name="checkout-account"),
    path("auth/password/create/", SetPasswordView.as_view(), name="password-create"),
    path("me/", MeView.as_view(), name="me"),
    path("store/banners/", public_banners, name="store-banners"),
    path("store/promo-menu/", public_promo_menu, name="store-promo-menu"),
    path("store/home-hero/", public_home_hero, name="store-home-hero"),
    path("catalog/search/", store_search, name="store-search"),
    path("community/media/", store_media, name="community-media"),
    path("community/mural/", mural, name="community-mural-list"),
    path("store/contacts/", public_contacts, name="store-contacts"),
    path("club/advantage/", public_club_advantage, name="club-advantage"),
    path("club/status/", club_status_view, name="club-status"),
    path("marketing/qr/<slug:code>/", marketing.scan, name="marketing-scan"),
    path("marketing/visit/", marketing.visit, name="marketing-visit"),
    path("marketing/leads/", marketing.create_lead, name="marketing-lead"),
    path("crm/signup/", marketing.crm_signup, name="crm-signup"),
    path("marketing/subscription-promo/", marketing.subscription_promo, name="marketing-subscription-promo"),
    path("site/visita/", site_visit, name="site-visit"),
    path("tracking/config/", tracking.config, name="tracking-config"),
    path("tracking/touch/", tracking.touch, name="tracking-touch"),
    path("tracking/events/", tracking.events, name="tracking-events"),
    path("tracking/conversions/", tracking.conversions, name="tracking-conversions"),
    path("tracking/catalog/meta.csv", tracking.catalog_feed, name="tracking-catalog"),
    path("checkout/quote/", quote, name="quote"),
    path("checkout/store/", checkout, name="checkout-store"),
    path("checkout/subscription/", contract_kit_view, name="checkout-subscription"),
    path("checkout/subscription/coupon/", club_coupon_view, name="checkout-subscription-coupon"),
    path("checkout/food/", contract_food_view, name="checkout-food"),
    path("checkout/food/quote/", quote_food_view, name="checkout-food-quote"),
    path("checkout/delivery-days/", delivery_days_view, name="checkout-delivery-days"),
    path("checkout/subscription/shipping/", subscription_shipping_view, name="checkout-subscription-shipping"),
    path("me/reviews/", submit_review, name="review"),
    path("payments/asaas/webhook/", asaas_webhook, name="asaas-webhook"),
    path("payments/simulate/", simulate_payment, name="simulate-payment"),
    path("logistics/melhorenvio/callback/", melhorenvio_callback, name="melhorenvio-callback"),
    path("logistics/melhorenvio/webhook/", melhorenvio_webhook, name="melhorenvio-webhook"),
    path("fiscal/focusnfe/webhook/", focusnfe_webhook, name="focusnfe-webhook"),
    path("ops/metrics/", metrics_view, name="ops-metrics"),
    path("ops/export/", export_view, name="ops-export"),
    path("admin/", include("apps.backoffice.urls")),
    path("", include(router.urls)),
]
