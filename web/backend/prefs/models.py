from django.db import models


class ChatSettings(models.Model):
    """What the bot does with links in one chat: a private chat (chat_id = user id) or a channel."""

    class Language(models.TextChoices):
        RU = "ru", "Русский"
        UK = "uk", "Українська"
        EN = "en", "English"

    class Length(models.TextChoices):
        SHORT = "short", "Коротко"
        FULL = "full", "Подробно"

    chat_id = models.BigIntegerField(primary_key=True)
    title = models.CharField(max_length=255, blank=True)
    send_media = models.BooleanField("Присылать видео и фото", default=True)
    summary = models.BooleanField("Выжимка к видео и фото", default=True)
    articles = models.BooleanField("Выжимка обычных ссылок", default=True)
    music = models.BooleanField("Музыка в фото-постах", default=True)
    instagram = models.BooleanField("Instagram", default=True)
    tiktok = models.BooleanField("TikTok", default=True)
    youtube = models.BooleanField("YouTube", default=True)
    language = models.CharField("Язык выжимки", max_length=2, choices=Language.choices, default=Language.RU)
    length = models.CharField("Длина выжимки", max_length=5, choices=Length.choices, default=Length.FULL)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.BigIntegerField(null=True, blank=True)

    FIELDS = ("send_media", "summary", "articles", "music", "instagram", "tiktok", "youtube", "language", "length")

    class Meta:
        verbose_name = "настройки чата"
        verbose_name_plural = "настройки чатов"

    def __str__(self):
        return self.title or str(self.chat_id)

    @classmethod
    def for_chat(cls, chat_id: int) -> "ChatSettings":
        """Saved settings of the chat or an unsaved object with defaults."""
        return cls.objects.filter(chat_id=chat_id).first() or cls(chat_id=chat_id)
