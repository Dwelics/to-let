"""Admin helpers shared by several apps."""

from __future__ import annotations

from django.contrib import admin
from django.core.exceptions import ValidationError

from apps.core.phone import mask_phone


class PhoneAdminMixin:
    """For admins of models with `phone` + `phone_hash` (see apps.core.models.PhoneHashMixin).

    - Lists show a masked phone, never the full number.
    - The search box also finds a phone number typed in any common format, by its keyed hash
      (encrypted phones cannot be searched directly).
    """

    @admin.display(description="Phone")
    def masked_phone(self, obj) -> str:
        return mask_phone(obj.phone)

    def get_search_results(self, request, queryset, search_term):
        results, may_have_duplicates = super().get_search_results(request, queryset, search_term)
        try:
            phone_hash = self.model.hash_for(search_term)
        except ValidationError:
            return results, may_have_duplicates
        return results | queryset.filter(phone_hash=phone_hash), may_have_duplicates
