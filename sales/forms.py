from inventory.models import Inventory
from django import forms
from .models import *


class SaleForm(forms.ModelForm):

    class Meta:

        model = Sale

        fields = [
            'customer',
            'payment_method',
            'tax',
            'discount'
        ]

        widgets = {

            'customer': forms.Select(attrs={
                'class': 'form-control sales-input'
            }),

            'payment_method': forms.Select(attrs={
                'class': 'form-control sales-input'
            }),

            'tax': forms.Select(attrs={
                'class': 'form-control sales-input'
            }),

            'discount': forms.Select(attrs={
                'class': 'form-control sales-input'
            }),

        }


class TaxForm(forms.ModelForm):

    class Meta:

        model = Tax

        fields = ['name', 'tax_percentage', 'active', 'categories']
        widgets = {'categories': forms.CheckboxSelectMultiple(attrs={'class': 'form-check-input'})}


class DiscountForm(forms.ModelForm):

    class Meta:
        model = Discount
        fields = [
            'name',
            'percentage',
            'start_date',
            'end_date',
            'active',
            'min_spend',
            'categories',
        ]

        widgets = {
            'name': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': 'e.g. Christmas Sale'
            }),

            'percentage': forms.NumberInput(attrs={
                'class': 'form-control',
                'step': '0.01'
            }),

            'start_date': forms.DateInput(attrs={
                'class': 'form-control',
                'type': 'date'
            }),

            'end_date': forms.DateInput(attrs={
                'class': 'form-control',
                'type': 'date'
            }),

            'active': forms.CheckboxInput(attrs={
                'class': 'form-check-input'
            }),

            'min_spend': forms.NumberInput(attrs={
                'class': 'form-control',
                'step': '0.01',
                'min': '0',
                'placeholder': 'No minimum'
            }),

            'categories': forms.CheckboxSelectMultiple(attrs={'class': 'form-check-input'}),
        }

class ExpenseForm(forms.ModelForm):
    new_category = forms.CharField(required=False, max_length=60, label="New category",
                                   widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "Or type a new category"}))

    class Meta:
        model = Expense
        fields = ["description", "amount", "date", "category", "payment_method", "from_till", "reference", "note"]
        widgets = {
            "description": forms.TextInput(attrs={"class": "form-control", "placeholder": "e.g. Shop rent for January"}),
            "amount": forms.NumberInput(attrs={"class": "form-control", "step": "0.01", "min": "0.01"}),
            "date": forms.DateInput(attrs={"class": "form-control", "type": "date"}),
            "category": forms.Select(attrs={"class": "form-select"}),
            "payment_method": forms.Select(attrs={"class": "form-select"}),
            "from_till": forms.CheckboxInput(attrs={"class": "form-check-input"}),
            "reference": forms.TextInput(attrs={"class": "form-control", "placeholder": "Receipt or transfer number (optional)"}),
            "note": forms.Textarea(attrs={"class": "form-control", "rows": 3}),
        }

    def __init__(self, *args, business=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.business = business
        self.fields["category"].queryset = ExpenseCategory.objects.filter(business=business) if business else ExpenseCategory.objects.none()
        self.fields["category"].required = False
        self.fields["category"].empty_label = "Choose a category"

    def clean_amount(self):
        amount = self.cleaned_data["amount"]
        if amount <= 0:
            raise forms.ValidationError("The amount must be more than zero.")
        return amount

    def clean(self):
        data = super().clean()
        new = (data.get("new_category") or "").strip()
        if new and self.business:
            existing = ExpenseCategory.objects.filter(business=self.business, name__iexact=new).first()
            data["category"] = existing or ExpenseCategory.objects.create(business=self.business, name=new)
        if data.get("from_till") and data.get("payment_method") not in (None, "Cash"):
            self.add_error("from_till", "Only a cash payment can come out of the till drawer.")
        return data
