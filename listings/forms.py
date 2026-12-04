from django import forms
from .models import Listing, PrivateMessage, ListingComment, Location


class ListingForm(forms.ModelForm):
    location_ref = forms.ModelChoiceField(
        queryset=Location.objects.all(),
        required=True,
        label="Miejscowość",
        empty_label="-- Wybierz miejscowość z listy --",
        widget=forms.Select(attrs={'class': 'form-select'})
    )

    class Meta:
        model = Listing
        fields = ['title', 'category', 'description', 'price', 'is_negotiable', 'condition', 'location_ref']
        widgets = {
            'title': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'np. Rower górski Trek'}),
            'category': forms.Select(attrs={'class': 'form-select'}),
            'description': forms.Textarea(attrs={'class': 'form-control', 'rows': 5}),
            'price': forms.NumberInput(attrs={'class': 'form-control', 'placeholder': 'Pozostaw puste, jeśli za darmo'}),
            'condition': forms.Select(attrs={'class': 'form-select'}),
            'is_negotiable': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }


class MessageForm(forms.ModelForm):
    class Meta:
        model = PrivateMessage
        fields = ['content', 'image']
        widgets = {
            'content': forms.Textarea(attrs={
                'class': 'form-control',
                'rows': 3,
                'placeholder': 'Wpisz treść wiadomości...'
            }),
            'image': forms.FileInput(attrs={
                'class': 'form-control form-control-sm',
                'accept': 'image/*'
            }),
        }
        labels = {
            'content': 'Treść wiadomości',
            'image': 'Załącz zdjęcie (opcjonalnie)'
        }


class ListingCommentForm(forms.ModelForm):
    class Meta:
        model = ListingComment
        fields = ['content']
        widgets = {
            'content': forms.Textarea(attrs={
                'class': 'form-control',
                'rows': 3,
                'placeholder': 'Napisz komentarz lub zadaj pytanie dotyczące oferty...'
            }),
        }
        labels = {
            'content': 'Twój komentarz'
        }