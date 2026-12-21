from django.contrib import admin

from .models import ChatSettings


@admin.register(ChatSettings)
class ChatSettingsAdmin(admin.ModelAdmin):
    list_display = ("chat_id", "title", "send_media", "summary", "articles", "music", "language", "length", "updated_at")
    list_filter = ("send_media", "summary", "language", "length")
    search_fields = ("chat_id", "title")
    readonly_fields = ("updated_at", "updated_by")
