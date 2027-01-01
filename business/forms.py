from django import forms
from .models import *
from django.contrib.auth.models import User
from datetime import date, datetime
from dateutil.relativedelta import relativedelta


class DateInput(forms.DateInput):
    input_type = 'date'


class TimeInput(forms.TimeInput):
    input_type = 'time'


class BootstrapStylesMixin:
    form_fields = None

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        if self.form_fields:
            for fieldname in self.form_fields:
                self.fields[fieldname].widget.attrs = {'class': 'form-control'}
        else:
            raise ValueError('The form_field should be set')


class BusinessForm(forms.ModelForm):

    class Meta:
        model = Business
        fields = ['name', 'description', 'business_type', 'logo', 'document_language', 'auto_apply_charges', 'tax_pricing', 'tax_base', 'tax_by_product']

        widgets = {

            'auto_apply_charges': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'tax_by_product': forms.CheckboxInput(attrs={'class': 'form-check-input'}),

            'name': forms.TextInput(attrs={
                'class': 'form-control auth-input',
                'placeholder': 'Business Name'
            }),

            'description': forms.Textarea(attrs={
                'class': 'form-control auth-input',
                'placeholder': 'Business Description',
                'rows': 5
            }),

            'business_type': forms.TextInput(attrs={
                'class': 'form-control auth-input',
                'placeholder': 'Business Type',
            }),
        }

    SETTINGS_ONLY = ('auto_apply_charges', 'tax_pricing', 'tax_base', 'tax_by_product')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from AIBusinessAssistant.uilang import LANGUAGES
        self.fields['document_language'] = forms.ChoiceField(
            choices=[(code, name) for code, name, _dir in LANGUAGES],
            required=False,
            initial='en',
            widget=forms.Select(attrs={'class': 'form-select auth-input'}),
        )

        self.fields['tax_pricing'] = forms.ChoiceField(
            choices=[('exclusive', 'Tax is added on top of the price'), ('inclusive', 'Prices already include the tax')],
            required=False, initial='exclusive', widget=forms.Select(attrs={'class': 'form-select auth-input'}))
        self.fields['tax_base'] = forms.ChoiceField(
            choices=[('before_discount', 'Tax on the full price (discount taken off afterwards)'),
                     ('after_discount', 'Tax on the price after the discount')],
            required=False, initial='before_discount', widget=forms.Select(attrs={'class': 'form-select auth-input'}))

        if not self.instance.pk:
            # Registration has no tax settings on its page: a new business keeps the defaults instead of "all unticked".
            for name in self.SETTINGS_ONLY:
                self.fields.pop(name, None)

    def clean_tax_pricing(self):
        return self.cleaned_data.get('tax_pricing') or 'exclusive'

    def clean_tax_base(self):
        return self.cleaned_data.get('tax_base') or 'before_discount'

    def clean_document_language(self):
        return self.cleaned_data.get('document_language') or 'en'

    def clean_name(self):
        name = self.cleaned_data.get('name')

        if not name:
            raise forms.ValidationError('This field is required')

        # CHECK IF ANOTHER BUSINESS ALREADY USES THIS NAME
        existing_business = Business.objects.filter(
            name__iexact=name
        ).exclude(id=self.instance.id).first()

        if existing_business:
            raise forms.ValidationError(
                f'Sorry "{name}" already exists.'
            )

        return name

    def clean_description(self):
        description = self.cleaned_data.get('description')

        if not description:
            raise forms.ValidationError('This field is required')

        return description

    def clean_business_type(self):
        business_type = self.cleaned_data.get('business_type')

        if not business_type:
            raise forms.ValidationError('This field is required')

        return business_type
