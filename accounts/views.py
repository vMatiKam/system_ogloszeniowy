import uuid
from django.shortcuts import render, redirect
from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.decorators import login_required
from django.core.mail import send_mail
from django.conf import settings

from .models import UserProfile
from .forms import RegisterForm, UserUpdateForm, ProfileUpdateForm
from listings.models import Listing


def register_view(request):
    if request.method == 'POST':
        form = RegisterForm(request.POST)
        if form.is_valid():
            user = form.save(commit=False)
            user.is_active = False
            user.save()

            token = str(uuid.uuid4())
            user.profile.activation_token = token
            user.profile.save()

            protocol = 'https' if request.is_secure() else 'http'
            activation_link = f"{protocol}://{request.get_host()}/accounts/activate/{token}/"

            print(f"\n==========================================", flush=True)
            print(f"CZYSTY LINK AKTYWACYJNY DLA {user.username}:", flush=True)
            print(activation_link, flush=True)
            print(f"==========================================\n", flush=True)

            mail_subject = 'Aktywacja konta w serwisie ogłoszeniowym'
            message = f"Cześć {user.username}!\n\nKliknij poniższy link, aby aktywować konto:\n{activation_link}"

            send_mail(
                mail_subject,
                message,
                settings.DEFAULT_FROM_EMAIL,
                [user.email],
                fail_silently=False,
            )

            messages.success(request, 'Konto zostało utworzone! Wysłaliśmy link aktywacyjny na Twój adres e-mail.')
            return redirect('login')
    else:
        form = RegisterForm()
    return render(request, 'accounts/register.html', {'form': form})


def activate_account(request, token):
    try:
        profile = UserProfile.objects.get(activation_token=token)
        user = profile.user
        user.is_active = True
        user.save()

        profile.activation_token = None
        profile.save()

        messages.success(request, 'Twoje konto zostało pomyślnie aktywowane! Możesz się teraz zalogować.')
        return redirect('login')
    except UserProfile.DoesNotExist:
        messages.error(request, 'Link aktywacyjny jest nieprawidłowy lub został już wykorzystany.')
        return redirect('register')


@login_required
def profile_view(request):
    edit_mode = request.GET.get('edit') == '1'

    if request.method == 'POST':
        u_form = UserUpdateForm(request.POST, instance=request.user)
        p_form = ProfileUpdateForm(request.POST, instance=request.user.profile)
        if u_form.is_valid() and p_form.is_valid():
            u_form.save()
            p_form.save()
            messages.success(request, 'Twój profil został zaktualizowany!')
            return redirect('profile')
        edit_mode = True
    else:
        u_form = UserUpdateForm(instance=request.user)
        p_form = ProfileUpdateForm(instance=request.user.profile)

    # Pobieranie maksymalnie 10 ostatnio przeglądanych ogłoszeń z sesji
    recent_ids = request.session.get('recently_viewed', [])
    recent_listings_dict = Listing.objects.in_bulk(recent_ids)
    recently_viewed = [recent_listings_dict[lid] for lid in recent_ids if lid in recent_listings_dict]

    context = {
        'u_form': u_form,
        'p_form': p_form,
        'edit_mode': edit_mode,
        'recently_viewed': recently_viewed,
    }
    return render(request, 'accounts/profile.html', context)


@login_required
def delete_account_view(request):
    if request.method == 'POST':
        password = request.POST.get('confirm_password', '')
        if not request.user.check_password(password):
            messages.error(request, 'Nieprawidłowe hasło. Konto nie zostało usunięte.')
            return redirect('profile')

        user = request.user
        logout(request)
        user.delete()
        messages.success(request, 'Twoje konto oraz powiązane dane zostały trwale usunięte zgodnie z RODO.')
        return redirect('listing_list')

    return redirect('profile')