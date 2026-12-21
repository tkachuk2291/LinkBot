import logging

from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.exceptions import NotFound
from rest_framework.response import Response
from rest_framework.views import APIView

from . import services, telegram
from .auth import HasInternalToken
from .models import ChatSettings
from .serializers import MeSerializer, SettingsSerializer


def chat_item(chat_id: int, title: str, kind: str) -> dict:
    return {"id": chat_id, "title": title, "kind": kind, "settings": SettingsSerializer(ChatSettings.for_chat(chat_id)).data}


class MeView(APIView):
    """The viewer and every chat whose settings they can change."""

    @extend_schema(responses=MeSerializer)
    def get(self, request):
        user = request.user
        chats = [chat_item(user.id, "Личные сообщения", "private")]
        for chat_id in services.manageable_channels(user):
            chats.append(chat_item(chat_id, telegram.chat_title(chat_id) or f"Канал {chat_id}", "channel"))
        return Response({"id": user.id, "name": user.first_name, "owner": user.is_owner, "chats": chats})


class ChatSettingsView(APIView):
    """Read or change one chat's settings."""

    def chat(self, request, chat_id: int) -> ChatSettings:
        if not services.can_manage(request.user, chat_id):
            raise NotFound("chat not found")
        return ChatSettings.for_chat(chat_id)

    @extend_schema(responses=SettingsSerializer)
    def get(self, request, chat_id: int):
        return Response(SettingsSerializer(self.chat(request, chat_id)).data)

    @extend_schema(request=SettingsSerializer, responses=SettingsSerializer)
    def patch(self, request, chat_id: int):
        item = self.chat(request, chat_id)
        serializer = SettingsSerializer(item, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        if chat_id < 0 and not item.title:
            item.title = telegram.chat_title(chat_id)
        serializer.save(updated_by=request.user.id)
        logging.info("Settings changed", extra={"chat_id": chat_id, "user_id": request.user.id,
                                                "changes": serializer.validated_data})
        return Response(serializer.data, status=status.HTTP_200_OK)


class InternalSettingsView(APIView):
    """Settings for the bot itself; protected by X-Internal-Token."""

    authentication_classes = []
    permission_classes = [HasInternalToken]

    @extend_schema(responses=SettingsSerializer)
    def get(self, request, chat_id: int):
        return Response(SettingsSerializer(ChatSettings.for_chat(chat_id)).data)
