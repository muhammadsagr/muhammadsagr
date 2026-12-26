from datetime import datetime, time, timedelta

from django import forms
from django.db.models import Q
from django.utils import timezone

from .models import Action, AuditLog


def _start_of(day) -> datetime:
    return timezone.make_aware(datetime.combine(day, time.min))


class AuditFilterForm(forms.Form):
    """قيمة غير صالحة في الرابط تُهمل ولا تُسقط الصفحة."""

    q = forms.CharField(label="المستخدم أو المشروع أو العنصر", required=False, max_length=200)
    action = forms.ChoiceField(
        label="الحدث", choices=[("", "كل الأحداث"), *Action.choices], required=False
    )
    since = forms.DateField(
        label="من تاريخ", required=False, widget=forms.DateInput(attrs={"type": "date"})
    )
    until = forms.DateField(
        label="إلى تاريخ", required=False, widget=forms.DateInput(attrs={"type": "date"})
    )

    def results(self):
        self.is_valid()
        data = self.cleaned_data
        found = AuditLog.objects.all()
        if data.get("action"):
            found = found.filter(action=data["action"])
        if data.get("since"):
            found = found.filter(created_at__gte=_start_of(data["since"]))
        if data.get("until") and data["until"].year < 9999:
            found = found.filter(created_at__lt=_start_of(data["until"] + timedelta(days=1)))
        if data.get("q"):
            condition = Q(ip_address__startswith=data["q"])
            for column in ("username", "project_name", "target"):
                condition |= Q(**{f"{column}__icontains": data["q"]})
            found = found.filter(condition)
        return found
