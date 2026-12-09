from django.db import models
from django.contrib.auth.models import User
from django.utils.text import slugify
from django.utils import timezone


class Location(models.Model):
    name = models.CharField(max_length=100, verbose_name="Miejscowość")
    voivodeship = models.CharField(max_length=100, verbose_name="Województwo")
    latitude = models.FloatField(verbose_name="Szerokość geograficzna (lat)")
    longitude = models.FloatField(verbose_name="Długość geograficzna (lon)")

    class Meta:
        verbose_name = "Lokalizacja"
        verbose_name_plural = "Lokalizacje"
        ordering = ['name', 'voivodeship']
        unique_together = ('name', 'voivodeship')

    def __str__(self):
        return f"{self.name} ({self.voivodeship})"


class Category(models.Model):
    name = models.CharField(max_length=100, verbose_name="Nazwa kategorii")
    slug = models.SlugField(unique=True)
    parent = models.ForeignKey(
        'self',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='children',
        verbose_name="Kategoria nadrzędna"
    )
    # Lista nazw dodatkowych parametrów dla kategorii, np. ["Rok produkcji", "Przebieg (km)", "Pojemność"]
    custom_fields = models.JSONField(
        default=list,
        blank=True,
        verbose_name="Dodatkowe parametry (lista JSON)"
    )
    order = models.PositiveIntegerField(default=0, verbose_name="Kolejność")

    class Meta:
        verbose_name = "Kategoria"
        verbose_name_plural = "Kategorie"
        ordering = ['order', 'name']

    def __str__(self):
        if self.parent:
            return f"{self.parent.name} -> {self.name}"
        return self.name


class Listing(models.Model):
    CONDITION_CHOICES = [
        ('new', 'Nowy'),
        ('used', 'Używany'),
        ('damaged', 'Uszkodzony'),
    ]

    STATUS_CHOICES = [
        ('active', 'Aktywne'),
        ('sold', 'Sprzedane / Zakończone'),
        ('archived', 'Zarchiwizowane'),
        ('draft', 'Szkic / Ukryte'),
    ]

    title = models.CharField(max_length=200, verbose_name="Tytuł")
    slug = models.SlugField(max_length=220, unique=True, blank=True)
    description = models.TextField(verbose_name="Opis")

    price = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name="Cena (zostaw puste dla bezpłatnych)"
    )
    is_negotiable = models.BooleanField(default=False, verbose_name="Do negocjacji")

    condition = models.CharField(max_length=10, choices=CONDITION_CHOICES, null=True, blank=True, verbose_name="Stan")
    status = models.CharField(max_length=15, choices=STATUS_CHOICES, default='active', verbose_name="Status")

    category = models.ForeignKey(Category, on_delete=models.CASCADE, related_name='listings', verbose_name="Kategoria")
    owner = models.ForeignKey(User, on_delete=models.CASCADE, related_name='listings', verbose_name="Właściciel")

    # Pozostawione dla kompatybilności ze starymi rekordami, nowe zdjęcia trafiają do ListingImage
    image = models.ImageField(upload_to='listings_photos/', null=True, blank=True, verbose_name="Zdjęcie główne (legacy)")

    # Ujednolicona geolokalizacja
    location_ref = models.ForeignKey(
        Location,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='listings',
        verbose_name="Miejscowość z bazy"
    )
    location = models.CharField(max_length=100, verbose_name="Miejscowość (nazwa)")
    latitude = models.FloatField(null=True, blank=True, verbose_name="Szerokość geograficzna")
    longitude = models.FloatField(null=True, blank=True, verbose_name="Długość geograficzna")

    # Dynamiczne parametry zależne od kategorii (przechowywane jako JSONB w PostgreSQL)
    extra_attributes = models.JSONField(default=dict, blank=True, verbose_name="Dodatkowe parametry")

    views_count = models.PositiveIntegerField(default=0, verbose_name="Liczba wyświetleń")
    archived_at = models.DateTimeField(null=True, blank=True, verbose_name="Data archiwizacji")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Data dodania")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Data aktualizacji")

    class Meta:
        verbose_name = "Ogłoszenie"
        verbose_name_plural = "Ogłoszenia"
        ordering = ['-created_at']

    def __str__(self):
        return self.title

    def save(self, *args, **kwargs):
        if not self.slug:
            base_slug = slugify(self.title)
            slug = base_slug
            counter = 1
            while Listing.objects.filter(slug=slug).exists():
                slug = f"{base_slug}-{counter}"
                counter += 1
            self.slug = slug

        # Automatyczne uzupełnienie współrzędnych i nazwy, gdy wybrano lokalizację z listy
        if self.location_ref:
            self.location = self.location_ref.name
            self.latitude = self.location_ref.latitude
            self.longitude = self.location_ref.longitude

        if self.status == 'archived' and not self.archived_at:
            self.archived_at = timezone.now()
        elif self.status != 'archived':
            self.archived_at = None

        super().save(*args, **kwargs)

    @property
    def display_price(self):
        if self.price is None or self.price == 0:
            return "Bezpłatnie"
        return f"{self.price} zł"

    @property
    def main_image(self):
        """Zwraca główne zdjęcie z nowej galerii lub fallback do starego pola image."""
        first_img = self.images.filter(is_main=True).first() or self.images.first()
        if first_img:
            return first_img.image
        return self.image


class ListingImage(models.Model):
    listing = models.ForeignKey(Listing, on_delete=models.CASCADE, related_name='images', verbose_name="Ogłoszenie")
    image = models.ImageField(upload_to='listings_photos/', max_length=500, verbose_name="Zdjęcie")
    is_main = models.BooleanField(default=False, verbose_name="Zdjęcie główne")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Zdjęcie ogłoszenia"
        verbose_name_plural = "Zdjęcia ogłoszeń"
        ordering = ['-is_main', 'id']

    def __str__(self):
        return f"Zdjęcie dla: {self.listing.title}"


class ListingComment(models.Model):
    listing = models.ForeignKey(Listing, on_delete=models.CASCADE, related_name='comments', verbose_name="Ogłoszenie")
    author = models.ForeignKey(User, on_delete=models.CASCADE, related_name='listing_comments', verbose_name="Autor opinii")
    content = models.TextField(verbose_name="Treść komentarza")

    is_approved_by_ai = models.BooleanField(default=True, verbose_name="Zatwierdzone przez AI")
    ai_flag_reason = models.CharField(max_length=255, null=True, blank=True, verbose_name="Powód flagi AI")

    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Data dodania")

    class Meta:
        verbose_name = "Komentarz pod ogłoszeniem"
        verbose_name_plural = "Komentarze pod ogłoszeniami"
        ordering = ['-created_at']

    def __str__(self):
        return f"Komentarz {self.author.username} pod {self.listing.title}"


class PrivateMessage(models.Model):
    listing = models.ForeignKey(Listing, on_delete=models.CASCADE, related_name='messages', verbose_name="Ogłoszenie")
    sender = models.ForeignKey(User, on_delete=models.CASCADE, related_name='sent_messages', verbose_name="Nadawca")
    recipient = models.ForeignKey(User, on_delete=models.CASCADE, related_name='received_messages', verbose_name="Odbiorca")
    content = models.TextField(blank=True, verbose_name="Treść wiadomości")
    image = models.ImageField(upload_to='chat_attachments/', null=True, blank=True, verbose_name="Załącznik graficzny")

    is_read = models.BooleanField(default=False, verbose_name="Przeczytana")
    is_archived = models.BooleanField(default=False, verbose_name="Zarchiwizowana")

    is_blocked_by_ai = models.BooleanField(default=False, verbose_name="Zabronione przez AI")
    ai_flag_reason = models.CharField(max_length=255, null=True, blank=True, verbose_name="Powód blokady")

    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Data wysłania")

    class Meta:
        verbose_name = "Wiadomość prywatna"
        verbose_name_plural = "Wiadomości prywatne"


class Favorite(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='favorites', verbose_name="Użytkownik")
    listing = models.ForeignKey(Listing, on_delete=models.CASCADE, related_name='favorited_by', verbose_name="Ogłoszenie")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Data dodania")

    class Meta:
        verbose_name = "Ulubione ogłoszenie"
        verbose_name_plural = "Ulubione ogłoszenia"
        unique_together = ('user', 'listing')

    def __str__(self):
        return f"{self.user.username} -> {self.listing.title}"


class AbuseReport(models.Model):
    STATUS_CHOICES = [
        ('pending', 'Oczekuje na weryfikację'),
        ('resolved_banned', 'Rozwiązane – użytkownik zablokowany'),
        ('resolved_deleted', 'Rozwiązane – treść usunięta'),
        ('dismissed', 'Odrzucone (brak naruszeń)'),
    ]

    reporter = models.ForeignKey(User, on_delete=models.CASCADE, related_name='filed_reports', verbose_name="Zgłaszający")
    reported_user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='reports_against', verbose_name="Zgłoszony użytkownik")
    listing = models.ForeignKey(Listing, on_delete=models.CASCADE, related_name='reports', verbose_name="Dotyczy ogłoszenia")
    reason = models.TextField(verbose_name="Powód zgłoszenia przez użytkownika")

    # Wstępna ocena ryzyka wygenerowana przez mikroserwis AI w Go
    ai_risk_score = models.PositiveIntegerField(default=0, verbose_name="Ocena ryzyka AI (0-100)")
    ai_summary = models.TextField(null=True, blank=True, verbose_name="Analiza i podsumowanie AI")

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending', verbose_name="Status zgłoszenia")
    moderator_notes = models.TextField(null=True, blank=True, verbose_name="Notatka moderatora")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Data zgłoszenia")

    class Meta:
        verbose_name = "Zgłoszenie nadużycia"
        verbose_name_plural = "Zgłoszenia nadużyć"
        ordering = ['-ai_risk_score', '-created_at']

    def __str__(self):
        return f"Zgłoszenie #{self.id}: {self.reported_user.username} (AI: {self.ai_risk_score}%)"