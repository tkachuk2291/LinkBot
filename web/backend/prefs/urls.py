from django.urls import path, register_converter

from . import views


class ChatIdConverter:
    """Telegram chat id: channels and groups are negative."""

    regex = r"-?\d+"

    def to_python(self, value):
        return int(value)

    def to_url(self, value):
        return str(value)


register_converter(ChatIdConverter, "chat")

urlpatterns = [
    path("me", views.MeView.as_view(), name="me"),
    path("chats/<chat:chat_id>/settings", views.ChatSettingsView.as_view(), name="chat-settings"),
    path("internal/settings/<chat:chat_id>", views.InternalSettingsView.as_view(), name="internal-settings"),
]
