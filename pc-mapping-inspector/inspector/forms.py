from django import forms
from django.db.models import Q

from .models import Folder, Mapping
from .search import MIN_LENGTH


class UploadChoiceForm(forms.Form):
    """يختار ملفاً محللاً من المشروع، أو أحدثها إن لم يصح المطلوب."""

    upload = forms.ModelChoiceField(label="الملف", queryset=None, required=False, empty_label=None)

    def __init__(self, data, *, project):
        self.uploads = project.uploads.analyzed()
        requested = data.get("upload", "")
        self.selected_upload = None
        if requested.isdecimal() and len(requested) < 19:
            self.selected_upload = self.uploads.filter(pk=requested).first()
        self.selected_upload = self.selected_upload or self.uploads.first()
        data = data.copy()
        data["upload"] = self.selected_upload.pk if self.selected_upload else ""
        super().__init__(data)
        self.fields["upload"].queryset = self.uploads
        self.fields["upload"].label_from_instance = _upload_label


class MappingFilterForm(UploadChoiceForm):
    """تصفية القائمة. قيمة غير صالحة في الرابط تُهمل ولا تُسقط الصفحة."""

    KINDS = [("", "Mappings"), ("mapplet", "Mapplets"), ("all", "الكل")]
    STATUSES = [
        ("", "كل الحالات"),
        ("partial", "فيها حقول ناقصة"),
        ("unconnected", "فيها حقول غير موصولة"),
        ("approximate", "فيها حقول تقديرية"),
        ("complete", "كل حقولها كاملة"),
    ]

    field_order = ["q", "upload", "folder", "kind", "status"]

    q = forms.CharField(label="بحث بالاسم أو الوصف", required=False, max_length=200)
    folder = forms.ModelChoiceField(
        label="المجلد", queryset=None, required=False, empty_label="كل المجلدات"
    )
    kind = forms.ChoiceField(label="النوع", choices=KINDS, required=False)
    status = forms.ChoiceField(label="حالة النسب", choices=STATUSES, required=False)

    def __init__(self, data, *, project):
        super().__init__(data, project=project)
        self.fields["folder"].queryset = Folder.objects.filter(
            upload=self.selected_upload
        ).order_by("name")

    def results(self):
        if self.selected_upload is None:
            return Mapping.objects.none()
        self.is_valid()
        data = self.cleaned_data
        found = Mapping.objects.filter(upload=self.selected_upload).select_related("folder")
        if data.get("kind") != "all":
            found = found.filter(is_mapplet=data.get("kind") == "mapplet")
        if data.get("folder"):
            found = found.filter(folder=data["folder"])
        if data.get("q"):
            found = found.filter(Q(name__icontains=data["q"]) | Q(description__icontains=data["q"]))
        match data.get("status"):
            case "partial":
                found = found.filter(fields_partial__gt=0)
            case "unconnected":
                found = found.filter(fields_unconnected__gt=0)
            case "approximate":
                found = found.filter(fields_approximate__gt=0)
            case "complete":
                found = found.filter(
                    fields_complete__gt=0,
                    fields_partial=0,
                    fields_unconnected=0,
                    fields_approximate=0,
                )
        return found.order_by("name", "pk")


class SearchForm(UploadChoiceForm):
    field_order = ["q", "upload"]

    q = forms.CharField(
        label="جدول أو حقل أو نص داخل تعبير",
        max_length=200,
        min_length=MIN_LENGTH,
        error_messages={
            "required": "اكتب ما تبحث عنه.",
            "min_length": "اكتب حرفين على الأقل.",
            "max_length": "نص البحث طويل. الحد 200 حرف.",
        },
    )


class ImpactForm(UploadChoiceForm):
    DOWN, UP = "down", "up"
    DIRECTIONS = [(DOWN, "ما يتأثر به"), (UP, "ما يعتمد عليه")]
    field_order = ["table", "column", "direction", "upload"]

    table = forms.CharField(
        label="الجدول",
        required=False,
        max_length=300,
        widget=forms.TextInput(attrs={"list": "tables", "autocomplete": "off", "dir": "ltr"}),
    )
    column = forms.ChoiceField(label="الحقل", required=False)
    direction = forms.ChoiceField(label="الاتجاه", choices=DIRECTIONS, required=False)

    def set_columns(self, columns: list[str]) -> None:
        self.fields["column"].choices = [("", "كل الحقول"), *((c, c) for c in columns)]


def _upload_label(upload) -> str:
    version = f" · {upload.version}" if upload.version else ""
    return f"{upload.original_name} · {upload.environment.upper()}{version}"
