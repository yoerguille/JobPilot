from django import forms
from django.contrib.auth.decorators import permission_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods

from .models import TechnologyNote


class TechnologyForm(forms.ModelForm):
    class Meta:
        model = TechnologyNote
        fields = ["tasks", "source", "published"]


@permission_required("offers.view_technologynote", raise_exception=True)
@require_http_methods(["GET", "POST"])
def technology_dashboard(request, pk=None):
    if not request.user.is_staff:
        raise PermissionDenied
    pending = TechnologyNote.objects.filter(published=False)
    note = None
    form = None
    if pk is not None:
        if not request.user.has_perm("offers.change_technologynote"):
            raise PermissionDenied
        note = get_object_or_404(TechnologyNote, pk=pk)
        form = TechnologyForm(request.POST if request.method == "POST" else None, instance=note)
        if request.method == "POST" and form.is_valid():
            form.save()
            return redirect("technology_dashboard")
    elif request.method == "POST":
        if not request.user.has_perm("offers.delete_technologynote"):
            raise PermissionDenied
        if request.POST.get("confirm") == "clear":
            pending.filter(pk__in=request.POST.getlist("pending_id")).delete()
        return redirect("technology_dashboard")
    return render(request, "offers/technology_dashboard.html", {
        "pending": pending, "published": TechnologyNote.objects.filter(published=True),
        "note": note, "form": form,
    })
