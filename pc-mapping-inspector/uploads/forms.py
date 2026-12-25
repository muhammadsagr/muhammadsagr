from django import forms
from django.conf import settings
from django.template.defaultfilters import filesizeformat

from core.parser import PowerCenterParseError, check_header

from .models import Upload


class UploadForm(forms.ModelForm):
    file = forms.FileField(
        label="ملف XML",
        error_messages={"required": "اختر ملفاً.", "empty": "الملف فارغ."},
        widget=forms.FileInput(attrs={"accept": ".xml,text/xml,application/xml"}),
    )

    class Meta:
        model = Upload
        fields = ["environment", "version"]
        help_texts = {"version": "اختياري، مثل 2026.1"}

    field_order = ["file", "environment", "version"]

    def __init__(self, *args, too_large: bool = False, **kwargs):
        super().__init__(*args, **kwargs)
        limit = filesizeformat(settings.UPLOAD_MAX_BYTES)
        self.fields["file"].help_text = f"الحد الأقصى {limit}"
        if too_large:
            self.fields["file"].error_messages["required"] = f"الملف أكبر من الحد {limit}."

    def clean_file(self):
        """يفحص المحتوى لا الامتداد. الفحص الكامل يجري في الخلفية."""
        file = self.cleaned_data["file"]
        try:
            file.seek(0)
            check_header(file.file)
        except PowerCenterParseError as exc:
            raise forms.ValidationError(str(exc)) from exc
        file.seek(0)
        return file
