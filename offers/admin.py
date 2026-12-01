from django.contrib import admin

from .models import TechnologyNote


@admin.register(TechnologyNote)
class TechnologyNoteAdmin(admin.ModelAdmin):
    list_display = ("name", "published", "first_offer")
    list_filter = ("published",)
    search_fields = ("name", "first_offer")
    readonly_fields = ("first_offer",)
