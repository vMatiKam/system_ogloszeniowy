from django import forms
from django.db.models import Case, When, F, IntegerField
from .models import Listing, PrivateMessage, ListingComment, Location, Category


class ListingForm(forms.ModelForm):
    category = forms.ModelChoiceField(
        queryset=Category.objects.select_related('parent').annotate(
            root_order=Case(
                When(parent__isnull=True, then=F('order')),
                default=F('parent__order'),
                output_field=IntegerField(),
            ),
            root_name=Case(
                When(parent__isnull=True, then=F('name')),
                default=F('parent__name'),
            ),
            is_sub=Case(
                When(parent__isnull=True, then=0),
                default=1,
                output_field=IntegerField(),
            )
        ).order_by('root_order', 'root_name', 'is_sub', 'order', 'name'),
        required=True,
        label="Kategoria",
        empty_label="-- Wybierz kategorię --",
        widget=forms.Select(attrs={'class': 'form-select'})
    )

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
            'description': forms.Textarea(attrs={'class': 'form-control', 'rows': 5}),
            'price': forms.NumberInput(attrs={'class': 'form-control', 'placeholder': 'Pozostaw puste, jeśli za darmo'}),
            'condition': forms.Select(attrs={'class': 'form-select'}),
            'is_negotiable': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['condition'].choices = [('', '-- Wybierz stan (opcjonalnie) --')] + list(Listing.CONDITION_CHOICES)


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