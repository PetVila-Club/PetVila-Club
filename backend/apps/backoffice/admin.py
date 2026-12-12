from django.contrib import admin

from .models import Campaign, CostItem, Coupon, HomeBanner, ProjectionScenario


@admin.register(CostItem)
class CostItemAdmin(admin.ModelAdmin):
    list_display = ["name", "category", "kind", "amount_cents", "rate_bp", "starts_on", "ends_on", "is_active"]
    list_filter = ["category", "kind", "is_active"]


@admin.register(Campaign)
class CampaignAdmin(admin.ModelAdmin):
    list_display = ["name", "channel", "status", "starts_on", "ends_on", "budget_cents", "spent_cents"]
    list_filter = ["channel", "status"]


@admin.register(Coupon)
class CouponAdmin(admin.ModelAdmin):
    list_display = ["code", "kind", "percent_bp", "amount_cents", "campaign", "valid_until", "is_active"]
    list_filter = ["kind", "is_active"]
    search_fields = ["code"]


@admin.register(ProjectionScenario)
class ProjectionScenarioAdmin(admin.ModelAdmin):
    list_display = ["name", "created_by", "updated_at"]


@admin.register(HomeBanner)
class HomeBannerAdmin(admin.ModelAdmin):
    list_display = ["name", "section", "department", "position", "is_active", "starts_at", "ends_at", "theme", "visual"]
    list_filter = ["section", "is_active", "theme"]
