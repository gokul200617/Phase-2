"""Setup screens (Django admin, staff only) for master data, curriculum and policies.

Approval fields are stamped with the acting admin; generation runs and scheduled sessions are
read-only here (they are produced only by the generator and changed only via publish).
"""
from django.contrib import admin
from django.utils import timezone

from . import models as m

admin.site.site_header = "Timetable platform – Setup"
admin.site.site_title = "Timetable Setup"
admin.site.index_title = "Master data, curriculum and policies"


class ApprovalStampMixin:
    """Record who approved, and log the change in the audit trail."""

    def save_model(self, request, obj, form, change):
        if hasattr(obj, "approved"):
            if obj.approved and (not change or form.has_changed()):
                obj.approved_by = request.user
                obj.approved_at = timezone.now()
            if not obj.approved:
                obj.approved_by = None
                obj.approved_at = None
        super().save_model(request, obj, form, change)
        sem = getattr(obj, "semester", None) or getattr(getattr(obj, "requirement", None), "semester", None)
        m.audit(request.user, f"setup.{obj._meta.model_name}.{'changed' if change else 'added'}", sem,
                f"{obj} (approved={getattr(obj, 'approved', '-')})")

    @admin.action(description="Approve selected (records you as approver)")
    def approve_selected(self, request, queryset):
        n = queryset.update(approved=True, approved_by=request.user, approved_at=timezone.now())
        m.audit(request.user, f"setup.{queryset.model._meta.model_name}.approved", None, f"{n} record(s)")

    @admin.action(description="Withdraw approval of selected")
    def unapprove_selected(self, request, queryset):
        n = queryset.update(approved=False, approved_by=None, approved_at=None)
        m.audit(request.user, f"setup.{queryset.model._meta.model_name}.unapproved", None, f"{n} record(s)")


class PeriodInline(admin.TabularInline):
    model = m.Period
    extra = 0


@admin.register(m.Semester)
class SemesterAdmin(admin.ModelAdmin):
    list_display = ("code", "name", "mode", "credit_policy", "published_run", "is_demo")
    inlines = [PeriodInline]
    readonly_fields = ("published_run",)
    fieldsets = (
        (None, {"fields": ("code", "name", "department", "is_demo", "working_days")}),
        ("Scheduling mode", {"fields": ("mode",), "description": "FIXED = teaching assignments are given; AUTO = the solver picks faculty from approved eligibility pools."}),
        ("Workload credit", {"fields": ("credit_policy", "theory_credit_pct", "lab_credit_pct", "tutorial_credit_pct")}),
        ("Inputs", {"fields": ("require_approved_submission",)}),
        ("Solver & priorities", {"fields": ("objective_order", "solver_time_limit_s", "solver_seed", "reproducible")}),
        ("Publishing", {"fields": ("published_run",), "description": "Changes only via the Publish action on a validated run."}),
    )


@admin.register(m.Faculty)
class FacultyAdmin(admin.ModelAdmin):
    list_display = ("faculty_id", "name", "department", "user", "active")
    search_fields = ("faculty_id", "name")
    list_filter = ("active", "department")


class BatchInline(admin.TabularInline):
    model = m.Batch
    extra = 0


@admin.register(m.Section)
class SectionAdmin(admin.ModelAdmin):
    list_display = ("code", "semester", "strength")
    list_filter = ("semester",)
    inlines = [BatchInline]


@admin.register(m.ElectiveGroup)
class ElectiveAdmin(admin.ModelAdmin):
    list_display = ("code", "semester", "strength")
    filter_horizontal = ("sections", "batches")


@admin.register(m.Room)
class RoomAdmin(admin.ModelAdmin):
    list_display = ("code", "kind", "capacity", "department", "active")
    list_filter = ("kind", "active")
    filter_horizontal = ("equipment",)


admin.site.register(m.Equipment)


@admin.register(m.Course)
class CourseAdmin(admin.ModelAdmin):
    list_display = ("code", "title", "department")
    search_fields = ("code", "title")


@admin.register(m.ResourceBooking)
class BookingAdmin(admin.ModelAdmin):
    list_display = ("semester", "room", "day", "start_period", "n_periods", "booked_by")
    list_filter = ("semester", "room")


@admin.register(m.FixedEvent)
class FixedEventAdmin(admin.ModelAdmin):
    list_display = ("title", "semester", "day", "start_period", "n_periods", "applies_to_all", "counts_toward_workload")
    filter_horizontal = ("sections", "batches", "faculty", "rooms")


class StaffingInline(admin.TabularInline):
    model = m.StaffingLink
    extra = 0
    readonly_fields = ("approved_by", "approved_at", "source")


class PinInline(admin.TabularInline):
    model = m.PinnedSession
    extra = 0


@admin.register(m.CurriculumRequirement)
class RequirementAdmin(ApprovalStampMixin, admin.ModelAdmin):
    list_display = ("course", "kind", "target_label", "sessions_per_week", "minutes_per_session", "staff_count", "priority", "approved")
    list_filter = ("semester", "kind", "approved")
    search_fields = ("course__code", "course__title")
    readonly_fields = ("approved_by", "approved_at")
    filter_horizontal = ("required_equipment", "allowed_rooms")
    list_per_page = 40
    fieldsets = (
        ("What is taught", {"fields": ("semester", "course", "kind"),
                            "description": "The official course component this requirement covers."}),
        ("Who attends (choose exactly one)", {"fields": ("section", "batch", "elective_group")}),
        ("Official weekly demand", {"fields": ("sessions_per_week", "minutes_per_session", "staff_count"),
                                    "description": "Exact counts the timetable must deliver. Teachers cannot change these."}),
        ("Room needs", {"fields": ("room_kind", "required_equipment", "allowed_rooms")}),
        ("Scheduling preferences", {"fields": ("priority", "preferred_band", "continuity")}),
        ("Approval", {"fields": ("approved", "approved_by", "approved_at"),
                      "description": "Only approved requirements are used for generation."}),
    )
    inlines = [StaffingInline, PinInline]
    actions = ["approve_selected", "unapprove_selected"]

    def save_formset(self, request, form, formset, change):
        instances = formset.save(commit=False)
        for obj in instances:
            if isinstance(obj, m.StaffingLink):
                if obj.approved:
                    obj.approved_by, obj.approved_at = request.user, timezone.now()
                else:
                    obj.approved_by = obj.approved_at = None
            obj.save()
        for obj in formset.deleted_objects:
            obj.delete()
        formset.save_m2m()


@admin.register(m.StaffingLink)
class StaffingAdmin(ApprovalStampMixin, admin.ModelAdmin):
    list_display = ("requirement", "faculty", "role", "approved", "approved_by", "source")
    list_filter = ("role", "approved", "requirement__semester")
    readonly_fields = ("approved_by", "approved_at")
    actions = ["approve_selected", "unapprove_selected"]


@admin.register(m.WorkloadPolicy)
class PolicyAdmin(ApprovalStampMixin, admin.ModelAdmin):
    list_display = ("faculty", "semester", "min_minutes", "max_minutes", "exact_minutes", "daily_max_minutes", "approved", "source_note")
    list_filter = ("semester", "approved")
    readonly_fields = ("approved_by", "approved_at")
    actions = ["approve_selected", "unapprove_selected"]
    fieldsets = (
        (None, {"fields": ("semester", "faculty", "source_note")}),
        ("Weekly limits (minutes)", {"fields": ("min_minutes", "max_minutes", "exact_minutes"),
                                     "description": "An exact target is a hard equality; leave empty if the policy has none."}),
        ("Per-type caps (minutes, optional)", {"fields": ("theory_max_minutes", "lab_max_minutes", "tutorial_max_minutes")}),
        ("Daily / consecutive limits (minutes, optional)", {"fields": ("daily_max_minutes", "max_consecutive_minutes")}),
        ("Other commitments", {"fields": ("other_commitment_minutes",)}),
        ("Approval", {"fields": ("approved", "approved_by", "approved_at")}),
    )


@admin.register(m.GenerationRun)
class RunAdmin(admin.ModelAdmin):
    list_display = ("id", "semester", "status", "outcome", "validation_passed", "created_by", "created_at", "published_at")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(m.AuditLog)
class AuditAdmin(admin.ModelAdmin):
    list_display = ("created_at", "actor", "semester", "action", "detail")
    list_filter = ("action", "semester")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(m.HistoricalReferenceRow)
class HistoricalRowAdmin(admin.ModelAdmin):
    """Historical reference only — never used by generation. Map rows explicitly to official IDs."""

    list_display = ("source_file", "sheet", "row_number", "status", "mapped_faculty", "preview", "flags")
    list_filter = ("status", "source_file", "sheet")
    search_fields = ("cells",)
    fields = ("source_file", "sheet", "row_number", "cells", "flags", "status", "mapped_faculty", "mapped_by")
    readonly_fields = ("source_file", "sheet", "row_number", "cells", "flags", "mapped_by")

    def has_add_permission(self, request):
        return False

    def save_model(self, request, obj, form, change):
        if obj.mapped_faculty_id:
            obj.status = m.HistoricalReferenceRow.Status.MAPPED
            obj.mapped_by = request.user
        elif obj.status == m.HistoricalReferenceRow.Status.MAPPED:
            obj.status = m.HistoricalReferenceRow.Status.UNMAPPED
            obj.mapped_by = None
        super().save_model(request, obj, form, change)
        m.audit(request.user, "historical.mapped", None, f"{obj.source_file}/{obj.sheet}#{obj.row_number} -> {obj.mapped_faculty}")
