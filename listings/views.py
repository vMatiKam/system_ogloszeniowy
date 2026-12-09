import math
from django.shortcuts import render, get_object_or_404, redirect
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.db.models import Q, Count
from django.contrib.auth.models import User
from django.contrib.sessions.models import Session
from django.core.paginator import Paginator
from django.utils import timezone
from django.core.mail import send_mail
from django.conf import settings

from .models import Listing, ListingImage, Category, PrivateMessage, ListingComment, Favorite, Location, AbuseReport
from .forms import ListingForm, MessageForm, ListingCommentForm
from .moderation import analyze_text_content, analyze_content_with_ai, semantic_search_with_ai

from django.db.models import Q, Count, Value, DecimalField
from django.db.models.functions import Coalesce


def haversine_km(lat1, lon1, lat2, lon2):
    """Oblicza odległość w kilometrach między dwoma punktami GPS."""
    R = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * R * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def invalidate_user_sessions(user):
    """Natychmiast wylogowuje zbanowanego użytkownika ze wszystkich aktywnych sesji."""
    for session in Session.objects.filter(expire_date__gte=timezone.now()):
        data = session.get_decoded()
        if str(data.get('_auth_user_id')) == str(user.id):
            session.delete()


# 1. Wyszukiwarka (klasyczna + semantyczna AI w Go), filtrowanie i paginacja
def listing_list(request):
    listings_qs = Listing.objects.filter(status='active').select_related('category', 'location_ref', 'owner').prefetch_related('images')
    categories = Category.objects.filter(parent=None).prefetch_related('children')
    locations = Location.objects.all()

    clear_filters = request.GET.get('clear') == '1'
    query = request.GET.get('q', '').strip()
    category_slug = request.GET.get('category', '')
    condition = request.GET.get('condition', '')
    price_min = request.GET.get('price_min', '')
    price_max = request.GET.get('price_max', '')
    free_only = request.GET.get('free_only') == '1'
    sort_by = request.GET.get('sort', '-created_at')

    user_profile_location_id = None
    if request.user.is_authenticated and hasattr(request.user, 'profile') and request.user.profile.location_id:
        user_profile_location_id = request.user.profile.location_id

    if 'location_id' in request.GET:
        location_id = request.GET.get('location_id', '')
        radius_str = request.GET.get('radius', '-1')
    elif not clear_filters and user_profile_location_id:
        location_id = str(user_profile_location_id)
        radius_str = '-1'
    else:
        location_id = ''
        radius_str = '-1'

    try:
        per_page = int(request.GET.get('per_page', 10))
        if per_page not in [10, 20, 50]:
            per_page = 10
    except ValueError:
        per_page = 10

    try:
        radius_km = int(radius_str)
    except ValueError:
        radius_km = -1

    selected_category = None
    if category_slug:
        selected_category = get_object_or_404(Category, slug=category_slug)
        subcat_ids = list(selected_category.children.values_list('id', flat=True))
        listings_qs = listings_qs.filter(category_id__in=[selected_category.id] + subcat_ids)

    if condition:
        listings_qs = listings_qs.filter(condition=condition)

    if free_only:
        listings_qs = listings_qs.filter(Q(price=0) | Q(price__isnull=True))
    else:
        if price_min:
            try:
                listings_qs = listings_qs.filter(price__gte=float(price_min))
            except ValueError:
                pass

        if price_max:
            try:
                listings_qs = listings_qs.filter(price__lte=float(price_max))
            except ValueError:
                pass

    listings_qs = listings_qs.annotate(
        effective_price=Coalesce('price', Value(0), output_field=DecimalField(max_digits=10, decimal_places=2))
    )
    if sort_by == 'price':
        listings_qs = listings_qs.order_by('effective_price', '-created_at')
    elif sort_by == '-price':
        listings_qs = listings_qs.order_by('-effective_price', '-created_at')
    elif sort_by in ['created_at', '-created_at']:
        listings_qs = listings_qs.order_by(sort_by)

    # Wyszukiwanie semantyczne przez mikroserwis Go AI (z fallbackiem do klasycznego SQL)
    used_ai_search = False
    ai_matched_ids = []
    if query:
        ai_matched_ids = semantic_search_with_ai(query, listings_qs)
        if ai_matched_ids is not None:
            used_ai_search = True
            listings_qs = listings_qs.filter(id__in=ai_matched_ids)
        else:
            listings_qs = listings_qs.filter(Q(title__icontains=query) | Q(description__icontains=query))

    selected_location = None
    if location_id:
        selected_location = Location.objects.filter(id=location_id).first()

    listings_list = list(listings_qs)
    if used_ai_search and ai_matched_ids and not request.GET.get('sort'):
        rank_map = {listing_id: idx for idx, listing_id in enumerate(ai_matched_ids)}
        listings_list.sort(key=lambda item: rank_map.get(item.id, 9999))

    if selected_location:
        filtered_by_distance = []
        for item in listings_list:
            if item.latitude is not None and item.longitude is not None:
                dist = haversine_km(selected_location.latitude, selected_location.longitude, item.latitude, item.longitude)
                if radius_km == -1 or dist <= radius_km or (radius_km == 0 and item.location_ref_id == selected_location.id):
                    item.distance_km = round(dist, 1)
                    filtered_by_distance.append(item)
            elif radius_km == -1 or item.location.lower() == selected_location.name.lower():
                item.distance_km = 0.0 if item.location.lower() == selected_location.name.lower() else None
                filtered_by_distance.append(item)
        listings_list = filtered_by_distance

    paginator = Paginator(listings_list, per_page)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)

    query_params = request.GET.copy()
    if 'page' in query_params:
        del query_params['page']
    filter_querystring = query_params.urlencode()

    user_favorite_ids = []
    if request.user.is_authenticated:
        user_favorite_ids = list(Favorite.objects.filter(user=request.user).values_list('listing_id', flat=True))

    context = {
        'page_obj': page_obj,
        'listings': page_obj,
        'categories': categories,
        'locations': locations,
        'selected_category': selected_category,
        'selected_location': selected_location,
        'location_id': str(location_id),
        'radius_km': radius_km,
        'per_page': per_page,
        'filter_querystring': filter_querystring,
        'query': query,
        'used_ai_search': used_ai_search,
        'condition': condition,
        'price_min': price_min,
        'price_max': price_max,
        'free_only': free_only,
        'sort_by': sort_by,
        'user_favorite_ids': user_favorite_ids,
    }
    return render(request, 'listings/listing_list.html', context)


# 2. Szczegóły ogłoszenia + zapis w historii przeglądania (10 ostatnich)
def listing_detail(request, slug):
    listing = get_object_or_404(Listing.objects.prefetch_related('images'), slug=slug)
    comments = listing.comments.filter(is_approved_by_ai=True)

    recent_ids = request.session.get('recently_viewed', [])
    if listing.id in recent_ids:
        recent_ids.remove(listing.id)
    recent_ids.insert(0, listing.id)
    request.session['recently_viewed'] = recent_ids[:10]

    is_favorite = False
    if request.user.is_authenticated:
        is_favorite = Favorite.objects.filter(user=request.user, listing=listing).exists()

    if request.method == 'POST' and request.user.is_authenticated:
        if listing.status != 'active':
            messages.error(request, "To ogłoszenie zostało zakończone lub zarchiwizowane. Nie można dodawać komentarzy.")
            return redirect('listing_detail', slug=listing.slug)

        comment_form = ListingCommentForm(request.POST)
        if comment_form.is_valid():
            comment = comment_form.save(commit=False)
            comment.listing = listing
            comment.author = request.user

            is_clean, _, reason = analyze_content_with_ai(text=comment.content, context="comment")
            if not is_clean:
                comment.is_approved_by_ai = False
                comment.ai_flag_reason = reason
                comment.save()
                messages.error(request, f"Komentarz zablokowany przez moderację AI: {reason}")
            else:
                comment.save()
                messages.success(request, "Twój komentarz został opublikowany!")

            return redirect('listing_detail', slug=listing.slug)
    else:
        comment_form = ListingCommentForm()

    if request.method == 'GET':
        listing.views_count += 1
        listing.save(update_fields=['views_count'])

    context = {
        'listing': listing,
        'comments': comments,
        'comment_form': comment_form,
        'is_favorite': is_favorite,
    }
    return render(request, 'listings/listing_detail.html', context)


@login_required
def listing_create(request):
    if request.method == 'POST':
        form = ListingForm(request.POST)
        files = request.FILES.getlist('images')
        if form.is_valid():
            listing = form.save(commit=False)
            listing.owner = request.user

            # Moderacja treści ogłoszenia przez AI
            is_clean, _, reason = analyze_content_with_ai(
                text=f"{listing.title}\n{listing.description}",
                context="listing"
            )
            if not is_clean:
                messages.error(request, f"Ogłoszenie zablokowane przez moderację AI: {reason}")
                return render(request, 'listings/listing_create.html', {'form': form})

            param_keys = request.POST.getlist('param_key')
            param_vals = request.POST.getlist('param_val')
            extra = {}
            for k, v in zip(param_keys, param_vals):
                if k.strip() and v.strip():
                    extra[k.strip()] = v.strip()
            listing.extra_attributes = extra
            listing.save()

            # Zapis wielu zdjęć na Cloudinary + weryfikacja obrazów przez mikroserwis Go AI
            rejected_photos = 0
            for idx, f in enumerate(files):
                img_obj = ListingImage.objects.create(
                    listing=listing,
                    image=f,
                    is_main=(idx == 0)
                )
                img_ok, _, _ = analyze_content_with_ai(image_url=img_obj.image.url, context="listing_image")
                if not img_ok:
                    img_obj.delete()
                    rejected_photos += 1

            if rejected_photos > 0:
                messages.warning(request, f"Odrzucono {rejected_photos} zdjęć niezgodnych z regulaminem przez moderację AI.")

            messages.success(request, 'Twoje ogłoszenie zostało pomyślnie dodane!')
            return redirect('listing_detail', slug=listing.slug)
    else:
        initial = {}
        if hasattr(request.user, 'profile') and request.user.profile.location:
            initial['location_ref'] = request.user.profile.location
        form = ListingForm(initial=initial)

    return render(request, 'listings/listing_create.html', {'form': form})


# 3. Zarządzanie własnymi ogłoszeniami (Aktywne i Archiwum)
@login_required
def my_listings(request):
    tab = request.GET.get('tab', 'active')
    if tab == 'archived':
        listings = Listing.objects.filter(owner=request.user, status='archived').order_by('-archived_at', '-created_at')
    else:
        listings = Listing.objects.filter(owner=request.user).exclude(status='archived').order_by('-created_at')

    archived_count = Listing.objects.filter(owner=request.user, status='archived').count()
    active_count = Listing.objects.filter(owner=request.user).exclude(status='archived').count()

    return render(request, 'listings/my_listings.html', {
        'listings': listings,
        'tab': tab,
        'archived_count': archived_count,
        'active_count': active_count,
    })


@login_required
def listing_edit(request, slug):
    listing = get_object_or_404(Listing, slug=slug, owner=request.user)
    if request.method == 'POST':
        form = ListingForm(request.POST, instance=listing)
        files = request.FILES.getlist('images')
        delete_ids = request.POST.getlist('delete_images')

        if form.is_valid():
            listing = form.save(commit=False)

            param_keys = request.POST.getlist('param_key')
            param_vals = request.POST.getlist('param_val')
            extra = {}
            for k, v in zip(param_keys, param_vals):
                if k.strip() and v.strip():
                    extra[k.strip()] = v.strip()
            listing.extra_attributes = extra
            listing.save()

            if delete_ids:
                listing.images.filter(id__in=delete_ids).delete()

            has_main = listing.images.filter(is_main=True).exists()
            for idx, f in enumerate(files):
                img_obj = ListingImage.objects.create(
                    listing=listing,
                    image=f,
                    is_main=(not has_main and idx == 0)
                )
                img_ok, _, _ = analyze_content_with_ai(image_url=img_obj.image.url, context="listing_image")
                if not img_ok:
                    img_obj.delete()
                    messages.warning(request, "Jedno ze zdjęć zostało odrzucone przez moderację AI.")

            messages.success(request, 'Ogłoszenie zostało zaktualizowane!')
            return redirect('listing_detail', slug=listing.slug)
    else:
        form = ListingForm(instance=listing)

    return render(request, 'listings/listing_edit.html', {'form': form, 'listing': listing})


@login_required
def listing_delete(request, slug):
    listing = get_object_or_404(Listing, slug=slug, owner=request.user)
    if request.method == 'POST':
        listing.delete()
        messages.success(request, 'Ogłoszenie zostało trwale usunięte.')
        return redirect('my_listings')
    return render(request, 'listings/listing_confirm_delete.html', {'listing': listing})


@login_required
def toggle_status(request, slug):
    listing = get_object_or_404(Listing, slug=slug, owner=request.user)
    if listing.status == 'active':
        listing.status = 'sold'
        messages.info(request, f'Oznaczono ogłoszenie "{listing.title}" jako sprzedane/zakończone.')
    else:
        listing.status = 'active'
        messages.success(request, f'Aktywowano ponownie ogłoszenie "{listing.title}".')
    listing.save()
    return redirect('my_listings')


@login_required
def toggle_archive(request, slug):
    listing = get_object_or_404(Listing, slug=slug, owner=request.user)
    if listing.status != 'archived':
        listing.status = 'archived'
        listing.save()
        PrivateMessage.objects.filter(listing=listing).update(is_archived=True)
        messages.info(request, f'Ogłoszenie "{listing.title}" oraz powiązane konwersacje zostały przeniesione do archiwum.')
    else:
        listing.status = 'active'
        listing.save()
        PrivateMessage.objects.filter(listing=listing).update(is_archived=False)
        messages.success(request, f'Przywrócono ogłoszenie "{listing.title}" z archiwum.')
    return redirect('my_listings')


# 4. System Ulubionych
@login_required
def toggle_favorite(request, slug):
    listing = get_object_or_404(Listing, slug=slug)
    favorite, created = Favorite.objects.get_or_create(user=request.user, listing=listing)

    if not created:
        favorite.delete()
        messages.info(request, f'Usunięto "{listing.title}" z ulubionych.')
    else:
        messages.success(request, f'Dodano "{listing.title}" do ulubionych!')

    next_url = request.META.get('HTTP_REFERER')
    return redirect(next_url if next_url else 'listing_list')


@login_required
def my_favorites(request):
    favorites = Favorite.objects.filter(user=request.user).select_related('listing').order_by('-created_at')
    return render(request, 'listings/my_favorites.html', {'favorites': favorites})


# 5. Powiadomienia e-mail offline (helper)
def notify_recipient_if_offline(request, recipient, sender, listing):
    if not hasattr(recipient, 'profile') or not recipient.profile.email_notifications:
        return
    last_act = recipient.profile.last_activity
    is_offline = not last_act or (timezone.now() - last_act).total_seconds() > 300
    if is_offline and recipient.email:
        protocol = 'https' if request.is_secure() else 'http'
        chat_url = f"{protocol}://{request.get_host()}/chat/{listing.slug}/{sender.username}/"
        send_mail(
            subject=f"Nowa wiadomość od {sender.username} ws. {listing.title}",
            message=f"Cześć {recipient.username}!\n\nUżytkownik {sender.username} wysłał Ci nową wiadomość dotyczącą ogłoszenia \"{listing.title}\".\n\nOdpowiedz tutaj:\n{chat_url}",
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[recipient.email],
            fail_silently=True,
        )


# 6. Moduł konwersacji (ze zdjęciami, moderacją Go AI, archiwizacją i zgłoszeniami)
@login_required
def send_message(request, listing_slug):
    listing = get_object_or_404(Listing, slug=listing_slug, status='active')

    if listing.owner == request.user:
        messages.warning(request, "Nie możesz wysłać wiadomości do własnego ogłoszenia.")
        return redirect('listing_detail', slug=listing.slug)

    if request.method == 'POST':
        form = MessageForm(request.POST, request.FILES)
        if form.is_valid():
            msg = form.save(commit=False)
            if not msg.content and not msg.image:
                messages.error(request, "Wpisz treść wiadomości lub załącz zdjęcie.")
                return render(request, 'listings/send_message.html', {'form': form, 'listing': listing})

            msg.listing = listing
            msg.sender = request.user
            msg.recipient = listing.owner
            msg.save()

            img_url = msg.image.url if msg.image else ""
            is_clean, _, reason = analyze_content_with_ai(text=msg.content or "", image_url=img_url, context="message")
            if not is_clean:
                msg.is_blocked_by_ai = True
                msg.ai_flag_reason = reason
                msg.save(update_fields=['is_blocked_by_ai', 'ai_flag_reason'])
                messages.error(request, f"Wiadomość zablokowana przez moderację AI: {reason}")
                return redirect('listing_detail', slug=listing.slug)

            notify_recipient_if_offline(request, listing.owner, request.user, listing)
            messages.success(request, "Wiadomość została wysłana!")
            return redirect('chat_thread', listing_slug=listing.slug, username=listing.owner.username)
    else:
        form = MessageForm()

    return render(request, 'listings/send_message.html', {'form': form, 'listing': listing})


@login_required
def inbox_view(request):
    user = request.user
    messages_qs = PrivateMessage.objects.filter(
        Q(sender=user) | Q(recipient=user),
        is_blocked_by_ai=False
    ).select_related('listing', 'sender', 'recipient')

    threads_dict = {}
    for msg in messages_qs:
        partner = msg.recipient if msg.sender == user else msg.sender
        thread_key = (msg.listing_id, partner.id)

        if thread_key not in threads_dict:
            threads_dict[thread_key] = {
                'listing': msg.listing,
                'partner': partner,
                'last_message': msg,
                'unread_count': 0
            }
        else:
            if msg.created_at > threads_dict[thread_key]['last_message'].created_at:
                threads_dict[thread_key]['last_message'] = msg

        if msg.recipient == user and not msg.is_read:
            threads_dict[thread_key]['unread_count'] += 1

    conversations = list(threads_dict.values())
    conversations.sort(key=lambda x: x['last_message'].created_at, reverse=True)

    return render(request, 'listings/inbox.html', {'conversations': conversations})


@login_required
def chat_thread_view(request, listing_slug, username):
    listing = get_object_or_404(Listing, slug=listing_slug)
    partner = get_object_or_404(User, username=username)
    user = request.user

    if user == partner:
        messages.warning(request, "Nie możesz pisać sam ze sobą.")
        return redirect('inbox')

    PrivateMessage.objects.filter(
        listing=listing, sender=partner, recipient=user, is_read=False
    ).update(is_read=True)

    chat_messages = PrivateMessage.objects.filter(
        listing=listing,
        is_blocked_by_ai=False
    ).filter(
        (Q(sender=user, recipient=partner) | Q(sender=partner, recipient=user))
    ).order_by('created_at')

    is_thread_archived = (listing.status == 'archived') or chat_messages.filter(is_archived=True).exists()

    if request.method == 'POST':
        if is_thread_archived:
            messages.error(request, "Ta konwersacja została zarchiwizowana, ponieważ ogłoszenie jest już nieaktywne.")
            return redirect('chat_thread', listing_slug=listing.slug, username=partner.username)

        form = MessageForm(request.POST, request.FILES)
        if form.is_valid():
            msg = form.save(commit=False)
            if not msg.content and not msg.image:
                messages.error(request, "Wpisz treść wiadomości lub załącz zdjęcie.")
                return redirect('chat_thread', listing_slug=listing.slug, username=partner.username)

            msg.sender = user
            msg.recipient = partner
            msg.listing = listing
            msg.save()

            img_url = msg.image.url if msg.image else ""
            is_clean, _, reason = analyze_content_with_ai(text=msg.content or "", image_url=img_url, context="message")
            if not is_clean:
                msg.is_blocked_by_ai = True
                msg.ai_flag_reason = reason
                msg.save(update_fields=['is_blocked_by_ai', 'ai_flag_reason'])
                messages.error(request, f"Wiadomość zablokowana przez moderację AI: {reason}")
            else:
                notify_recipient_if_offline(request, partner, user, listing)

            return redirect('chat_thread', listing_slug=listing.slug, username=partner.username)
    else:
        form = MessageForm()

    return render(request, 'listings/chat_thread.html', {
        'listing': listing,
        'partner': partner,
        'chat_messages': chat_messages,
        'form': form,
        'is_thread_archived': is_thread_archived,
    })


# 7. Zgłaszanie nadużyć (Flagowanie konwersacji z analizą Go AI) i Panel Moderatora
@login_required
def report_conversation(request, listing_slug, username):
    listing = get_object_or_404(Listing, slug=listing_slug)
    reported_user = get_object_or_404(User, username=username)

    if request.method == 'POST':
        reason = request.POST.get('reason', '').strip()
        if not reason:
            messages.error(request, "Podaj powód zgłoszenia.")
            return redirect('chat_thread', listing_slug=listing.slug, username=reported_user.username)

        msgs = PrivateMessage.objects.filter(
            listing=listing, sender=reported_user, recipient=request.user
        )
        combined_text = f"Powód zgłoszenia: {reason}\nWiadomości użytkownika:\n" + "\n".join(
            [m.content for m in msgs if m.content]
        )
        first_img = next((m.image.url for m in msgs if m.image), "")

        _, risk_score, ai_summary = analyze_content_with_ai(
            text=combined_text,
            image_url=first_img,
            context="report"
        )

        AbuseReport.objects.create(
            reporter=request.user,
            reported_user=reported_user,
            listing=listing,
            reason=reason,
            ai_risk_score=risk_score,
            ai_summary=ai_summary
        )
        messages.warning(request, "Konwersacja została zgłoszona, przeanalizowana przez AI i przekazana do moderacji.")
        return redirect('chat_thread', listing_slug=listing.slug, username=reported_user.username)

    return redirect('inbox')


@login_required
def moderator_panel(request):
    if not request.user.is_staff:
        messages.error(request, "Brak uprawnień moderatora.")
        return redirect('listing_list')

    active_tab = request.GET.get('tab', 'reports')
    user_query = request.GET.get('user_q', '').strip()
    user_status = request.GET.get('user_status', 'all')

    # Baza użytkowników z liczbą ogłoszeń
    users_qs = User.objects.annotate(listings_count=Count('listings')).order_by('-date_joined')
    if user_query:
        users_qs = users_qs.filter(Q(username__icontains=user_query) | Q(email__icontains=user_query))
    if user_status == 'active':
        users_qs = users_qs.filter(is_active=True)
    elif user_status == 'banned':
        users_qs = users_qs.filter(is_active=False)
    elif user_status == 'staff':
        users_qs = users_qs.filter(is_staff=True)

    reports = AbuseReport.objects.select_related('reporter', 'reported_user', 'listing').all()
    selected_report = None
    thread_messages = []

    report_id = request.GET.get('report_id')
    if report_id:
        selected_report = get_object_or_404(AbuseReport, id=report_id)
        thread_messages = PrivateMessage.objects.filter(
            listing=selected_report.listing
        ).filter(
            Q(sender=selected_report.reporter, recipient=selected_report.reported_user) |
            Q(sender=selected_report.reported_user, recipient=selected_report.reporter)
        ).order_by('created_at')

    if request.method == 'POST' and request.POST.get('report_id'):
        rep = get_object_or_404(AbuseReport, id=request.POST.get('report_id'))
        action = request.POST.get('action')
        rep.moderator_notes = request.POST.get('moderator_notes', '')

        if action == 'ban_user':
            rep.reported_user.is_active = False
            rep.reported_user.save()
            invalidate_user_sessions(rep.reported_user)
            rep.status = 'resolved_banned'
            messages.success(request, f"Użytkownik {rep.reported_user.username} został zablokowany i wylogowany.")
        elif action == 'delete_content':
            PrivateMessage.objects.filter(
                listing=rep.listing,
                sender=rep.reported_user,
                recipient=rep.reporter
            ).update(is_blocked_by_ai=True, ai_flag_reason="Usunięte przez moderatora")
            rep.status = 'resolved_deleted'
            messages.info(request, "Treści wysłane przez zgłoszonego użytkownika zostały ukryte.")
        elif action == 'dismiss':
            rep.status = 'dismissed'
            messages.info(request, "Zgłoszenie zostało odrzucone.")

        rep.save()
        return redirect('moderator_panel')

    return render(request, 'listings/moderator_panel.html', {
        'active_tab': active_tab,
        'reports': reports,
        'selected_report': selected_report,
        'thread_messages': thread_messages,
        'users_list': users_qs,
        'user_query': user_query,
        'user_status': user_status,
        'total_users_count': User.objects.count(),
        'banned_users_count': User.objects.filter(is_active=False).count(),
    })


@login_required
def toggle_user_ban(request, user_id):
    if not request.user.is_staff:
        messages.error(request, "Brak uprawnień moderatora.")
        return redirect('listing_list')

    if request.method == 'POST':
        target_user = get_object_or_404(User, id=user_id)
        if target_user == request.user:
            messages.error(request, "Nie możesz zbanować własnego konta.")
            return redirect('/moderation/?tab=users')
        if target_user.is_superuser and not request.user.is_superuser:
            messages.error(request, "Nie możesz zbanować superadministratora.")
            return redirect('/moderation/?tab=users')

        target_user.is_active = not target_user.is_active
        target_user.save(update_fields=['is_active'])

        if not target_user.is_active:
            invalidate_user_sessions(target_user)
            messages.warning(request, f"Użytkownik {target_user.username} został ZBANOWANY i wylogowany ze wszystkich sesji.")
        else:
            messages.success(request, f"Użytkownik {target_user.username} został ODBANOWANY.")

    return redirect('/moderation/?tab=users')


@login_required
def moderator_delete_listing(request, slug):
    if not request.user.is_staff:
        messages.error(request, "Brak uprawnień moderatora.")
        return redirect('listing_detail', slug=slug)

    listing = get_object_or_404(Listing, slug=slug)
    if request.method == 'POST':
        title = listing.title
        owner_name = listing.owner.username
        reason = request.POST.get('mod_reason', '').strip()
        listing.delete()
        msg = f'Moderator usunął ogłoszenie "{title}" (autor: {owner_name}).'
        if reason:
            msg += f' Powód: {reason}'
        messages.warning(request, msg)
        return redirect('listing_list')

    return redirect('listing_detail', slug=slug)