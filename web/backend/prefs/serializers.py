from rest_framework import serializers

from .models import ChatSettings


class SettingsSerializer(serializers.ModelSerializer):
    class Meta:
        model = ChatSettings
        fields = ChatSettings.FIELDS


class ChatSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    title = serializers.CharField()
    kind = serializers.ChoiceField(choices=["private", "channel"])
    settings = SettingsSerializer()


class MeSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    owner = serializers.BooleanField()
    chats = ChatSerializer(many=True)
