from django import forms
from django.db.models import Exists, OuterRef, Q

from core.diff import KINDS
from inspector.forms import upload_label

from .models import ActionKind, ComparisonChange


class ComparisonForm(forms.Form):
    left = forms.ModelChoiceField(label="قبل", queryset=None, empty_label=None)
    right = forms.ModelChoiceField(label="بعد", queryset=None, empty_label=None)

    def __init__(self, *args, project, **kwargs):
        super().__init__(*args, **kwargs)
        uploads = project.uploads.analyzed()
        for field in self.fields.values():
            field.queryset = uploads
            field.label_from_instance = _label
        latest = list(uploads.values_list("pk", flat=True)[:2])
        if latest:
            self.initial = {"left": latest[-1], "right": latest[0]}


def _label(upload) -> str:
    return f"{upload_label(upload)} · {upload.created_at:%Y-%m-%d}"


class ItemFilterForm(forms.Form):
    """قيمة غير صالحة في الرابط تُهمل ولا تُسقط الصفحة."""

    q = forms.CharField(label="بحث في الأسماء والفروق", required=False, max_length=200)
    action = forms.ChoiceField(
        label="الفرق", choices=[("", "الكل"), *ActionKind.choices], required=False
    )
    kind = forms.ChoiceField(
        label="النوع", choices=[("", "كل الأنواع"), *KINDS.items()], required=False
    )

    def results(self, comparison):
        self.is_valid()
        data = self.cleaned_data
        found = comparison.items.all()
        for name in ("action", "kind"):
            if data.get(name):
                found = found.filter(**{name: data[name]})
        if data.get("q"):
            text = data["q"]
            inside = ComparisonChange.objects.filter(item=OuterRef("pk")).filter(
                Q(element__icontains=text) | Q(before__icontains=text) | Q(after__icontains=text)
            )
            found = found.filter(Q(name__icontains=text) | Exists(inside))
        return found.order_by("pk")
