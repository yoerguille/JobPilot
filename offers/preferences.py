"""Edit explicitly confirmed preferences for the shared local profile."""

from decimal import Decimal
from hashlib import sha256

from django import forms
from django.contrib import messages
from django.db import transaction
from django.http import Http404, HttpResponse, HttpResponseBadRequest
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from .matching import normalize
from .models import CVProfile, ProfilePreference
from .personal_fit import Dimension, Importance, OPTIONS, Scope, preference_label


EXAMPLES = {
    Dimension.ROLE: "Backend, analista funcional",
    Dimension.SECTOR: "Sanidad, banca",
    Dimension.LOCATION: "Sevilla, Málaga",
    Dimension.LEARNING: "Python, AWS",
}
PAY_FIELDS = ("minimum", "maximum", "currency", "basis", "period")


class PreferenceForm(forms.Form):
    minimum = forms.DecimalField(label="Mínimo", required=False, min_value=Decimal("0.01"),
                                 max_digits=10, decimal_places=2)
    maximum = forms.DecimalField(label="Máximo", required=False, min_value=Decimal("0.01"),
                                 max_digits=10, decimal_places=2)
    currency = forms.ChoiceField(label="Moneda", choices=[(c, c) for c in ("EUR", "USD", "GBP", "CHF")])
    basis = forms.ChoiceField(label="Base", choices=ProfilePreference.Basis.choices)
    period = forms.ChoiceField(label="Periodo", choices=ProfilePreference.Period.choices)
    importance = forms.ChoiceField(label="Importancia", choices=Importance.choices, initial=Importance.PREFERRED)
    scope = forms.ChoiceField(label="Aplicar a", choices=Scope.choices)

    def __init__(self, data, *, dimension, current, items):
        self.dimension = dimension
        self.others = [item for item in items if item != current and item.dimension == dimension]
        initial = {}
        if current:
            initial = {key: getattr(current, key) for key in self.base_fields}
            initial["values"] = current.values if dimension in OPTIONS else ", ".join(current.values)
        super().__init__(data, initial=initial)
        if dimension != Dimension.PAY:
            for field in PAY_FIELDS:
                del self.fields[field]
            if dimension in OPTIONS:
                self.fields["values"] = forms.MultipleChoiceField(
                    label="Opciones", choices=OPTIONS[dimension].items(), widget=forms.CheckboxSelectMultiple,
                )
            else:
                self.fields["values"] = forms.CharField(
                    label=dimension.label, max_length=400,
                    widget=forms.TextInput(attrs={"placeholder": EXAMPLES[dimension]}),
                )
            self.order_fields(["values", "importance", "scope"])
        if dimension == Dimension.MODE:
            del self.fields["scope"]

    def clean_values(self):
        values = self.cleaned_data["values"]
        if isinstance(values, str):
            values = [value.strip() for value in values.split(",") if value.strip()]
        unique = {normalize(value): value for value in values}
        if not unique or any(not any(c.isalnum() for c in value) for value in unique):
            raise forms.ValidationError("Indica al menos una opción válida.")
        return list(unique.values())

    def clean(self):
        data = super().clean()
        if self.errors:
            return data
        if self.dimension == Dimension.PAY:
            low, high = data["minimum"], data["maximum"]
            if low is None and high is None:
                raise forms.ValidationError("Indica un mínimo, un máximo o ambos.")
            if low is not None and high is not None and high < low:
                self.add_error("maximum", "El máximo debe ser igual o superior al mínimo.")
        scope = data.setdefault("scope", Scope.ALL)
        for other in self.others:
            if other.scope != scope:
                continue
            if other.importance == data["importance"]:
                raise forms.ValidationError("Ya existe esta combinación de importancia y ámbito. Edita la guardada.")
            if Importance.EXCLUDED in (other.importance, data["importance"]):
                if set(map(normalize, other.values)).intersection(map(normalize, data.get("values", []))):
                    raise forms.ValidationError("Esa opción también está marcada con la condición opuesta.")
        return data


@require_http_methods(["GET", "POST"])
@transaction.atomic
def preferences(request, pk=None):
    profile = CVProfile.objects.filter(pk=1).first()
    if not profile:
        messages.info(request, "Guarda primero tu perfil para configurar tus preferencias laborales.")
        return redirect("cv_profile")
    items = list(profile.preferences.select_for_update())
    current = next((item for item in items if item.pk == pk), None)
    if pk and (not current or current.creator_id != request.user.pk):
        raise Http404
    try:
        dimension = Dimension(current.dimension if current else request.GET.get("tipo", Dimension.MODE))
    except ValueError:
        raise Http404
    revision = [(item.pk, item.confirmed_at) for item in items]
    version = sha256(repr((request.user.pk, pk, dimension, revision)).encode()).hexdigest()
    submitted = request.method == "POST"
    form = PreferenceForm(request.POST if submitted else None, dimension=dimension, current=current, items=items)
    if submitted:
        if request.POST.get("version") != version:
            return HttpResponse("Las preferencias han cambiado. Recarga la página antes de continuar.", status=409)
        action = request.POST.get("action")
        if action == "remove" and current:
            current.delete()
            messages.success(request, "Preferencia eliminada.")
            return redirect("preferences")
        if action != "confirm":
            return HttpResponseBadRequest("Acción no válida.")
        if form.is_valid():
            item = current or ProfilePreference(profile=profile, creator=request.user, dimension=dimension)
            for field, value in form.cleaned_data.items():
                setattr(item, field, value)
            item.save()
            messages.success(request, "Preferencia guardada. Ya se aplica a las ofertas disponibles.")
            return redirect("preferences")
    for item in items:
        item.label = preference_label(item)
    return render(request, "offers/preferences.html", {
        "items": items, "current": current, "dimension": dimension, "dimensions": Dimension.choices,
        "version": version, "form": form,
    })
