from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend


class TenantAwareBackend(ModelBackend):
    """Lets students sign in with their short student ID on their institute's
    login page. Usernames are stored as ``<tenant-slug>-<student-id>`` to keep
    them globally unique; the plain username also works everywhere."""

    def authenticate(self, request, username=None, password=None, **kwargs):
        user = super().authenticate(request, username=username, password=password, **kwargs)
        if user is not None or not username:
            return user
        tenant = getattr(request, "tenant", None) if request is not None else None
        User = get_user_model()
        if tenant is None:
            return self._authenticate_unscoped(username, password)
        scoped = f"{tenant.slug}-{username}".lower()
        try:
            candidate = User.objects.get(username__iexact=scoped, tenant=tenant)
        except User.DoesNotExist:
            User().set_password(password)  # equalise timing
            return None
        if candidate.check_password(password) and self.user_can_authenticate(candidate):
            return candidate
        return None

    def _authenticate_unscoped(self, username, password):
        """Generic /login/ page with no institute context: accept a bare
        student ID only if exactly one active institute's student matches it
        *and* the password. Ambiguous IDs fail, so nobody is signed in to the
        wrong institute (they can use their institute's own login link)."""
        from apps.common.roles import Roles
        from apps.tenants.models import Tenant

        User = get_user_model()
        if "-" in username and User.objects.filter(username__iexact=username).exists():
            return None  # a real username that already failed the normal check
        slugs = Tenant.objects.filter(is_active=True).values_list("slug", flat=True)
        names = [f"{slug}-{username}".lower() for slug in slugs]
        candidates = list(User.objects.filter(username__in=names, role=Roles.STUDENT).select_related("tenant")[:5])
        if not candidates:
            User().set_password(password)  # equalise timing
            return None
        matches = [u for u in candidates if u.check_password(password) and self.user_can_authenticate(u)]
        return matches[0] if len(matches) == 1 else None

    def user_can_authenticate(self, user):
        if not super().user_can_authenticate(user):
            return False
        tenant = getattr(user, "tenant", None)
        return tenant is None or tenant.is_active
