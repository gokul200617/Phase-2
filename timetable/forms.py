from django import forms
from django.forms import BaseModelFormSet, modelformset_factory

from .models import Batch, Course, Section, SubmissionLine, TeacherSubmission


class SubmissionHeaderForm(forms.ModelForm):
    class Meta:
        model = TeacherSubmission
        fields = ["requested_minutes", "notes"]
        labels = {"requested_minutes": "Requested weekly workload (minutes)", "notes": "Notes for the reviewer"}
        widgets = {"notes": forms.Textarea(attrs={"rows": 3})}


class LineForm(forms.ModelForm):
    class Meta:
        model = SubmissionLine
        fields = ["course", "kind", "section", "batch", "proposed_sessions", "minutes_per_session", "intent"]
        labels = {
            "course": "Course code / subject",
            "kind": "Type",
            "section": "Section (if known)",
            "batch": "Batch (if known)",
            "proposed_sessions": "Sessions / week",
            "minutes_per_session": "Minutes / session",
            "intent": "Assignment",
        }

    def __init__(self, *args, semester=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.semester = semester
        if semester is not None:
            self.fields["course"].queryset = Course.objects.filter(curriculumrequirement__semester=semester).distinct()
            self.fields["section"].queryset = Section.objects.filter(semester=semester)
            self.fields["batch"].queryset = Batch.objects.filter(section__semester=semester).select_related("section")
        for f in ("proposed_sessions", "minutes_per_session"):
            self.fields[f].widget.attrs["min"] = 1

    def clean(self):
        data = super().clean()
        sec, batch = data.get("section"), data.get("batch")
        if batch and sec and batch.section_id != sec.id:
            raise forms.ValidationError("The batch does not belong to the chosen section.")
        if batch and not sec:
            data["section"] = batch.section
        for f in ("proposed_sessions", "minutes_per_session"):
            if data.get(f) is not None and data[f] < 1:
                self.add_error(f, "Must be at least 1.")
        return data


class BaseLineFormSet(BaseModelFormSet):
    def __init__(self, *args, semester=None, **kwargs):
        self.semester = semester
        super().__init__(*args, **kwargs)

    def get_form_kwargs(self, index):
        kw = super().get_form_kwargs(index)
        kw["semester"] = self.semester
        return kw

    @property
    def empty_form(self):
        form = self.form(auto_id=self.auto_id, prefix=self.add_prefix("__prefix__"), empty_permitted=True,
                         use_required_attribute=False, semester=self.semester)
        self.add_fields(form, None)
        return form


LineFormSet = modelformset_factory(SubmissionLine, form=LineForm, formset=BaseLineFormSet, extra=2, can_delete=True)


class ReturnForm(forms.Form):
    reason = forms.CharField(widget=forms.Textarea(attrs={"rows": 3}), label="Reason for returning (shown to the teacher)")
