from django import forms
from django.db.models import Q

from core.complexity import FACTORS
from core.rules_engine import DESCRIBED, LITERALS, RULES, UNCONNECTED
from inspector.forms import UploadChoiceForm
from inspector.models import Folder

from .models import ComplexityScore, DecisionStatus, Finding, Level, Severity

MAX_LINES = 200


class FindingFilterForm(UploadChoiceForm):
    """تصفية المخالفات. قيمة غير صالحة في الرابط تُهمل ولا تُسقط الصفحة."""

    STATUSES = [
        ("", DecisionStatus.OPEN.label),
        *DecisionStatus.choices[1:],
        ("returned", "عادت بعد معالجتها"),
        ("all", "الكل"),
    ]
    field_order = ["q", "status", "severity", "rule", "upload"]

    q = forms.CharField(label="بحث في الأسماء والتفاصيل", required=False, max_length=200)
    status = forms.ChoiceField(label="الحالة", choices=STATUSES, required=False)
    severity = forms.ChoiceField(
        label="الشدة", choices=[("", "كل الدرجات"), *Severity.choices], required=False
    )
    rule = forms.ChoiceField(
        label="القاعدة", choices=[("", "كل القواعد"), *RULES.items()], required=False
    )
    mapping = forms.IntegerField(
        required=False, min_value=1, max_value=2**63 - 1, widget=forms.HiddenInput
    )

    def results(self):
        if self.selected_upload is None:
            return Finding.objects.none()
        self.is_valid()
        data = self.cleaned_data
        found = Finding.objects.filter(upload=self.selected_upload)
        match data.get("status"):
            case "all":
                pass
            case "returned":
                found = found.filter(returned=True)
            case status:
                found = found.filter(status=status or DecisionStatus.OPEN)
        for name in ("severity", "rule", "mapping"):
            if data.get(name):
                found = found.filter(**{name: data[name]})
        if data.get("q"):
            condition = Q()
            for column in ("mapping_name", "object_name", "field", "detail"):
                condition |= Q(**{f"{column}__icontains": data["q"]})
            found = found.filter(condition)
        return found.order_by("-severity", "rule", "folder", "mapping_name", "object_name", "pk")


class AssessmentFilterForm(UploadChoiceForm):
    field_order = ["q", "level", "folder", "upload"]

    q = forms.CharField(label="بحث باسم الـ Mapping", required=False, max_length=200)
    level = forms.ChoiceField(
        label="المستوى", choices=[("", "كل المستويات"), *Level.choices], required=False
    )
    folder = forms.ModelChoiceField(
        label="المجلد", queryset=None, required=False, empty_label="كل المجلدات"
    )

    def __init__(self, data, *, project):
        super().__init__(data, project=project)
        folders = Folder.objects.filter(upload=self.selected_upload)
        self.fields["folder"].queryset = folders.order_by("name")

    def results(self):
        if self.selected_upload is None:
            return ComplexityScore.objects.none()
        self.is_valid()
        data = self.cleaned_data
        found = ComplexityScore.objects.filter(upload=self.selected_upload)
        if data.get("q"):
            found = found.filter(mapping__name__icontains=data["q"])
        if data.get("level"):
            found = found.filter(level=data["level"])
        if data.get("folder"):
            found = found.filter(mapping__folder=data["folder"])
        return found.select_related("mapping__folder").order_by("-points", "mapping__name", "pk")


class WeightsForm(forms.Form):
    medium = forms.FloatField(label="يبدأ المتوسط من", min_value=0.1, max_value=10_000)
    complex = forms.FloatField(label="يبدأ المعقد من", min_value=0.1, max_value=10_000)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for code, label in FACTORS.items():
            self.fields[code] = forms.FloatField(label=label, min_value=0, max_value=1000)
        for name in self.fields:
            self.fields[name].widget.attrs["step"] = "0.1"

    @staticmethod
    def initial_from(weights) -> dict:
        return {"medium": weights.medium, "complex": weights.complex, **weights.weights}

    def clean(self):
        data = {k: round(v, 1) for k, v in super().clean().items()}
        if {"medium", "complex"} <= data.keys() and data["medium"] >= data["complex"]:
            self.add_error("complex", "يجب أن يبدأ المعقد من درجة أعلى من المتوسط.")
        return data


class DecisionForm(forms.Form):
    status = forms.ChoiceField(label="الحالة الجديدة", choices=DecisionStatus)
    reason = forms.CharField(label="السبب", required=False, max_length=500)
    everything = forms.BooleanField(label="كل النتائج المطابقة للتصفية", required=False)

    def __init__(self, data=None):
        super().__init__(data, auto_id="decision_%s", initial={"status": DecisionStatus.ACCEPTED})

    def clean(self):
        data = super().clean()
        if data.get("status") == DecisionStatus.ACCEPTED and not data.get("reason"):
            self.add_error("reason", "اكتب سبب قبول المخالفة.")
        return data


class RuleForm(forms.Form):
    """الجزء المشترك. ``params`` يحوّل بين إعدادات القاعدة وحقول النموذج."""

    enabled = forms.BooleanField(label="تعمل هذه القاعدة", required=False)
    severity = forms.TypedChoiceField(label="الشدة", choices=Severity, coerce=int)

    @classmethod
    def initial_from(cls, config) -> dict:
        return {
            "enabled": config.enabled,
            "severity": int(config.severity),
            **cls.fields_from(config.params),
        }

    @staticmethod
    def fields_from(params: dict) -> dict:
        return params

    def params(self) -> dict:
        shared = RuleForm.base_fields
        return {name: v for name, v in self.cleaned_data.items() if name not in shared}


def _kinds(label: str, choices: dict[str, str]) -> forms.MultipleChoiceField:
    return forms.MultipleChoiceField(
        label=label,
        choices=list(choices.items()),
        required=False,
        widget=forms.CheckboxSelectMultiple,
    )


def _lines(text: str) -> list[str]:
    lines = [line.strip() for line in text.splitlines()]
    return list(dict.fromkeys(line for line in lines if line))


def _text(label: str, help_text: str, rows: int = 5) -> forms.CharField:
    return forms.CharField(
        label=label,
        help_text=help_text,
        required=False,
        max_length=20_000,
        widget=forms.Textarea(attrs={"rows": rows, "dir": "ltr", "class": "code-input"}),
    )


class LiteralsForm(RuleForm):
    categories = _kinds("ما يُعد مشبوهاً", LITERALS)
    words = _text("نصوص محظورة", "نص في كل سطر، كاسم خادم. يُبحث عنه داخل كل قيمة ثابتة.")
    allowed = _text("قيم مقبولة", "قيمة في كل سطر، تُطابق كاملةً ولا تُعد مخالفة.")

    @staticmethod
    def fields_from(params):
        text = {name: "\n".join(params.get(name, [])) for name in ("words", "allowed")}
        return {"categories": params.get("categories", []), **text}

    def clean_words(self):
        words = _lines(self.cleaned_data["words"])
        if any(len(word) < 2 for word in words):
            raise forms.ValidationError("كل نص محظور حرفان على الأقل.")
        return _limited(words)

    def clean_allowed(self):
        return _limited(_lines(self.cleaned_data["allowed"]))


class SqlForm(RuleForm):
    fragments = forms.BooleanField(
        label="تشمل شروط SQL أيضاً",
        help_text="مثل Source Filter وUser Defined Join.",
        required=False,
    )


class UnconnectedForm(RuleForm):
    kinds = _kinds("ما يُفحص", UNCONNECTED)


class DescriptionForm(RuleForm):
    kinds = _kinds("ما يلزمه وصف", DESCRIBED)


class NamingForm(RuleForm):
    case_sensitive = forms.BooleanField(label="التفريق بين الأحرف الكبيرة والصغيرة", required=False)
    prefixes = _text(
        "البادئات",
        "نوع العنصر ثم نقطتان ثم بادئاته مفصولة بفواصل. النوع غير المذكور لا يُفحص.",
        rows=20,
    )

    @staticmethod
    def fields_from(params):
        rows = (f"{k}: {', '.join(v)}" for k, v in params.get("prefixes", {}).items())
        return {**params, "prefixes": "\n".join(rows)}

    def clean_prefixes(self):
        result, seen = {}, set()
        for line in _limited(_lines(self.cleaned_data["prefixes"])):
            kind, _, listed = line.partition(":")
            kind, prefixes = kind.strip(), [p.strip() for p in listed.split(",") if p.strip()]
            if not kind or not prefixes:
                raise forms.ValidationError(f"سطر غير مفهوم: {line[:100]}")
            if kind.casefold() in seen:
                raise forms.ValidationError(f"النوع مكرر: {kind[:100]}")
            seen.add(kind.casefold())
            result[kind] = prefixes
        return result


def _limited(lines: list[str]) -> list[str]:
    if len(lines) > MAX_LINES:
        raise forms.ValidationError(f"الحد {MAX_LINES} سطر.")
    return lines


RULE_FORMS = {
    "credentials": RuleForm,
    "literals": LiteralsForm,
    "sql_override": SqlForm,
    "unconnected": UnconnectedForm,
    "naming": NamingForm,
    "description": DescriptionForm,
}
