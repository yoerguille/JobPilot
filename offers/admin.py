from django.contrib import admin

from .models import JobBoard, LearningResearch, TechnologyNote, TechnologyTask


@admin.register(JobBoard)
class JobBoardAdmin(admin.ModelAdmin):
    list_display = ("company", "source", "token", "region", "enabled")
    list_editable = ("enabled",)
    list_filter = ("source", "enabled")
    search_fields = ("company", "token")


@admin.register(TechnologyNote)
class TechnologyNoteAdmin(admin.ModelAdmin):
    list_display = ("name", "published", "first_offer")
    list_filter = ("published",)
    search_fields = ("name", "first_offer")
    readonly_fields = ("first_offer",)


@admin.register(TechnologyTask)
class TechnologyTaskAdmin(admin.ModelAdmin):
    list_display = ("technology", "task", "difficulty", "ecosystem", "enabled", "updated_at")
    list_filter = ("enabled", "difficulty", "ecosystem")
    search_fields = ("technology", "aliases", "task", "prerequisites", "transferable_experience")
    readonly_fields = ("updated_at",)


@admin.register(LearningResearch)
class LearningResearchAdmin(admin.ModelAdmin):
    list_display = ("title", "status", "updated_at", "retry_at")
    list_filter = ("status",)
    readonly_fields = ("fingerprint", "title", "status", "updated_at", "retry_at", "missing", "error")

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
