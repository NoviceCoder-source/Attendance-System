"""Generic tenant-scoped list/create/update views.

Each management screen subclasses these with a handful of attributes instead
of repeating the same filtering, scoping, pagination and audit code.
"""
from django.contrib import messages
from django.db.models import Q
from django.urls import reverse
from django.views.generic import CreateView, ListView, UpdateView

from apps.audit.services import log_action

from .permissions import RoleRequiredMixin, Roles, scoped_center_ids


def resolve(obj, accessor):
    if callable(accessor):
        return accessor(obj)
    value = obj
    for part in accessor.split("."):
        value = getattr(value, part, None)
        if value is None:
            return ""
        if callable(value) and not hasattr(value, "all"):
            value = value()
    if hasattr(value, "all"):
        return ", ".join(str(v) for v in value.all())
    if isinstance(value, bool):
        return "Yes" if value else "No"
    return value


class TenantScopedMixin(RoleRequiredMixin):
    model = None
    allowed_roles = tuple(Roles.MANAGERS)
    center_lookup = None  # ORM path from the model to Center, e.g. "batch__center"
    select_related = ()
    prefetch_related = ()

    def scoped_queryset(self):
        qs = self.model.objects.filter(tenant=self.request.tenant)
        center_ids = scoped_center_ids(self.request.user)
        if center_ids is not None and self.center_lookup:
            qs = qs.filter(**{f"{self.center_lookup}__in": center_ids}).distinct()
        if self.select_related:
            qs = qs.select_related(*self.select_related)
        if self.prefetch_related:
            qs = qs.prefetch_related(*self.prefetch_related)
        return qs


class TenantListView(TenantScopedMixin, ListView):
    template_name = "common/list.html"
    paginate_by = 25
    columns = ()  # sequence of (label, accessor)
    search_fields = ()
    title = ""
    create_url_name = None
    edit_url_name = None
    detail_url_name = None
    ordering = None

    def get_queryset(self):
        qs = self.scoped_queryset()
        term = self.request.GET.get("q", "").strip()
        if term and self.search_fields:
            query = Q()
            for field in self.search_fields:
                query |= Q(**{f"{field}__icontains": term})
            qs = qs.filter(query)
        if self.ordering:
            qs = qs.order_by(*self.ordering)
        return qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        rows = []
        for obj in ctx["object_list"]:
            link = None
            if self.detail_url_name:
                link = reverse(self.detail_url_name, args=[obj.pk])
            elif self.edit_url_name:
                link = reverse(self.edit_url_name, args=[obj.pk])
            rows.append({"obj": obj, "link": link, "cells": [resolve(obj, acc) for _, acc in self.columns]})
        ctx.update(
            title=self.title,
            headers=[label for label, _ in self.columns],
            rows=rows,
            q=self.request.GET.get("q", ""),
            create_url=reverse(self.create_url_name) if self.create_url_name else None,
            searchable=bool(self.search_fields),
        )
        return ctx


class TenantFormViewMixin(TenantScopedMixin):
    template_name = "common/form.html"
    title = ""
    list_url_name = None

    def get_queryset(self):
        return self.scoped_queryset()

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs.update(tenant=self.request.tenant, user=self.request.user)
        return kwargs

    def get_success_url(self):
        return reverse(self.list_url_name)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["title"] = self.title
        ctx["cancel_url"] = reverse(self.list_url_name) if self.list_url_name else None
        return ctx


class TenantCreateView(TenantFormViewMixin, CreateView):
    def form_valid(self, form):
        response = super().form_valid(form)
        log_action(self.request, "create", self.object)
        messages.success(self.request, f"{self.model._meta.verbose_name.capitalize()} created.")
        return response


class TenantUpdateView(TenantFormViewMixin, UpdateView):
    def form_valid(self, form):
        changed = {name: str(form.cleaned_data.get(name)) for name in form.changed_data}
        response = super().form_valid(form)
        log_action(self.request, "update", self.object, changes=changed)
        messages.success(self.request, f"{self.model._meta.verbose_name.capitalize()} updated.")
        return response
