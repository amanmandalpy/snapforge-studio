from django.contrib import admin

from .models import UserPreferences


@admin.register(UserPreferences)
class UserPreferencesAdmin(admin.ModelAdmin):
    list_display = ("user", "theme", "default_format", "default_viewport", "updated_at")
    search_fields = ("user__username", "user__email")
