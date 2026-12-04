from django.contrib import admin
from .models import Location, Category, Listing, ListingImage, ListingComment, PrivateMessage, Favorite, AbuseReport


@admin.register(Location)
class LocationAdmin(admin.ModelAdmin):
    list_display = ('name', 'voivodeship', 'latitude', 'longitude')
    list_filter = ('voivodeship',)
    search_fields = ('name',)


@admin.register(Favorite)
class FavoriteAdmin(admin.ModelAdmin):
    list_display = ('user', 'listing', 'created_at')


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ('name', 'slug', 'parent', 'order')
    prepopulated_fields = {'slug': ('name',)}


class ListingImageInline(admin.TabularInline):
    model = ListingImage
    extra = 1


@admin.register(Listing)
class ListingAdmin(admin.ModelAdmin):
    list_display = ('title', 'category', 'price', 'condition', 'status', 'location', 'owner', 'created_at')
    list_filter = ('category', 'status', 'condition', 'created_at')
    search_fields = ('title', 'description', 'location')
    prepopulated_fields = {'slug': ('title',)}
    inlines = [ListingImageInline]


@admin.register(ListingComment)
class ListingCommentAdmin(admin.ModelAdmin):
    list_display = ('listing', 'author', 'is_approved_by_ai', 'created_at')
    list_filter = ('is_approved_by_ai', 'created_at')
    search_fields = ('content', 'listing__title', 'author__username')


@admin.register(PrivateMessage)
class PrivateMessageAdmin(admin.ModelAdmin):
    list_display = ('sender', 'recipient', 'listing', 'is_archived', 'is_blocked_by_ai', 'created_at')
    list_filter = ('is_archived', 'is_blocked_by_ai')


@admin.register(AbuseReport)
class AbuseReportAdmin(admin.ModelAdmin):
    list_display = ('id', 'reported_user', 'reporter', 'listing', 'ai_risk_score', 'status', 'created_at')
    list_filter = ('status',)
    search_fields = ('reported_user__username', 'reporter__username', 'reason')