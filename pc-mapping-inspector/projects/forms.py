from django import forms

from accounts.models import User

from .models import Membership, Project


class ProjectForm(forms.ModelForm):
    class Meta:
        model = Project
        fields = ["name", "description"]
        widgets = {"description": forms.Textarea(attrs={"rows": 4})}

    def clean_name(self):
        # قيد القاعدة مشروط بحقل خارج النموذج، فلا يفحصه Django هنا.
        name = self.cleaned_data["name"]
        others = Project.objects.filter(name=name, is_deleting=False).exclude(pk=self.instance.pk)
        if others.exists():
            raise forms.ValidationError("يوجد مشروع بهذا الاسم.")
        return name


class ProjectDeleteForm(forms.Form):
    name = forms.CharField(label="اكتب اسم المشروع للتأكيد")

    def __init__(self, *args, project: Project, **kwargs):
        super().__init__(*args, **kwargs)
        self.project = project

    def clean_name(self):
        if self.cleaned_data["name"] != self.project.name:
            raise forms.ValidationError("الاسم لا يطابق اسم المشروع.")
        return self.cleaned_data["name"]


class MemberAddForm(forms.ModelForm):
    class Meta:
        model = Membership
        fields = ["user", "role"]

    def __init__(self, *args, project: Project, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance.project = project
        self.fields["user"].queryset = User.objects.filter(is_active=True).exclude(
            memberships__project=project
        )


class MemberRoleForm(forms.ModelForm):
    class Meta:
        model = Membership
        fields = ["role"]
