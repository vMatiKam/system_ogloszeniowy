from django.utils import timezone


class UpdateLastActivityMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated and hasattr(request.user, 'profile'):
            now = timezone.now()
            last = request.user.profile.last_activity
            # Aktualizuj maksymalnie raz na minutę, żeby nie obciążać bazy przy każdym kliknięciu
            if not last or (now - last).total_seconds() > 60:
                request.user.profile.__class__.objects.filter(pk=request.user.profile.pk).update(last_activity=now)

        return self.get_response(request)