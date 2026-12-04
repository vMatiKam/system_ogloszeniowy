from django.db import models
from django.contrib.auth.models import User
from django.db.models.signals import post_save
from django.dispatch import receiver


class UserProfile(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='profile', verbose_name="Użytkownik")
    phone_number = models.CharField(max_length=15, null=True, blank=True, verbose_name="Numer telefonu")
    location = models.ForeignKey(
        'listings.Location',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='users',
        verbose_name="Miejscowość"
    )
    city = models.CharField(max_length=100, null=True, blank=True, verbose_name="Miejscowość (tekst)")
    show_phone = models.BooleanField(default=True, verbose_name="Pokazuj telefon w ogłoszeniach")
    email_notifications = models.BooleanField(default=True, verbose_name="Powiadomienia e-mail o nowych wiadomościach")
    last_activity = models.DateTimeField(null=True, blank=True, verbose_name="Ostatnia aktywność")
    activation_token = models.CharField(max_length=64, null=True, blank=True, verbose_name="Token aktywacyjny")

    class Meta:
        verbose_name = "Profil użytkownika"
        verbose_name_plural = "Profile użytkowników"

    def save(self, *args, **kwargs):
        if self.location:
            self.city = self.location.name
        super().save(*args, **kwargs)

    def __str__(self):
        return f"Profil: {self.user.username}"


@receiver(post_save, sender=User)
def create_user_profile(sender, instance, created, **kwargs):
    if created:
        UserProfile.objects.create(user=instance)


@receiver(post_save, sender=User)
def save_user_profile(sender, instance, **kwargs):
    if not hasattr(instance, 'profile'):
        UserProfile.objects.create(user=instance)
    else:
        instance.profile.save()