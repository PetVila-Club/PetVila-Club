from rest_framework.decorators import api_view
from rest_framework.response import Response

from apps.core.services import get_setting, require_role
from apps.marketing.admin_api import MARKETING_VIEW

from . import reports


@api_view(["GET"])
def site_funnel(request):
    require_role(request.user, *MARKETING_VIEW)
    raw = request.query_params.get("days") or ""
    days = int(raw) if raw in {str(p) for p in reports.PERIODS} else 7
    return Response({**reports.funnel_report(days), "enabled": bool(get_setting("site_metrics_enabled"))})
