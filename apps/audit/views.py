from django.core.paginator import Paginator
from django.shortcuts import render

from apps.common.permissions import role_required
from apps.common.roles import Roles

from .models import AuditLog


@role_required(Roles.INSTITUTE_ADMIN, Roles.COORDINATOR)
def audit_log(request):
    qs = AuditLog.objects.filter(tenant=request.tenant).select_related("actor")
    action = request.GET.get("action")
    if action:
        qs = qs.filter(action=action)
    page = Paginator(qs, 50).get_page(request.GET.get("page"))
    actions = AuditLog.objects.filter(tenant=request.tenant).values_list("action", flat=True).distinct().order_by("action")
    return render(request, "audit/log.html", {"page": page, "actions": actions, "action": action})
