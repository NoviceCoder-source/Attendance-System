from django import forms

from .permissions import scoped_center_ids


def _has_tenant_field(model):
    return any(f.name == "tenant" for f in model._meta.get_fields() if getattr(f, "concrete", False))


def bootstrapify(form):
    """Apply Bootstrap 5 classes to every widget of a form."""
    for field in form.fields.values():
        widget = field.widget
        if isinstance(widget, (forms.CheckboxInput,)):
            css = "form-check-input"
        elif isinstance(widget, (forms.Select, forms.SelectMultiple)):
            css = "form-select"
        elif isinstance(widget, forms.CheckboxSelectMultiple):
            css = ""
        else:
            css = "form-control"
        if css:
            widget.attrs["class"] = (widget.attrs.get("class", "") + " " + css).strip()


class TenantFormMixin:
    """Limit every related-object choice to the current tenant (and the user's
    centers where applicable) and stamp new instances with the tenant."""

    def __init__(self, *args, tenant=None, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.tenant = tenant
        self.user = user
        # Stamp new instances now, not only in save(): model validation (e.g.
        # User.clean requiring a tenant) runs during is_valid(), before save().
        instance = getattr(self, "instance", None)
        if (tenant is not None and instance is not None and instance.pk is None
                and _has_tenant_field(type(instance)) and not instance.tenant_id):
            instance.tenant = tenant
        center_ids = scoped_center_ids(user) if user is not None and user.is_authenticated else None
        for field in self.fields.values():
            queryset = getattr(field, "queryset", None)
            if queryset is None:
                continue
            model = queryset.model
            if _has_tenant_field(model):
                queryset = queryset.filter(tenant=tenant) if tenant else queryset.none()
                if center_ids is not None and model._meta.label == "tenants.Center":
                    queryset = queryset.filter(id__in=center_ids)
                field.queryset = queryset
        bootstrapify(self)

    def save(self, commit=True):
        instance = super().save(commit=False)
        if _has_tenant_field(type(instance)) and not instance.tenant_id:
            instance.tenant = self.tenant
        if commit:
            instance.save()
            self.save_m2m()
        return instance


class NewPasswordInput(forms.PasswordInput):
    """For setting someone's password: asks the browser not to fill in the user's own saved one."""

    def __init__(self, attrs=None, **kwargs):
        super().__init__(attrs={"autocomplete": "new-password", **(attrs or {})}, **kwargs)


class DateInput(forms.DateInput):
    input_type = "date"

    def __init__(self, **kwargs):
        super().__init__(format="%Y-%m-%d", **kwargs)


class TimeInput(forms.TimeInput):
    input_type = "time"

    def __init__(self, **kwargs):
        super().__init__(format="%H:%M", **kwargs)


class DateTimeInput(forms.DateTimeInput):
    input_type = "datetime-local"

    def __init__(self, **kwargs):
        super().__init__(format="%Y-%m-%dT%H:%M", **kwargs)
