import hashlib
import hmac
import json
import tempfile
import time
from pathlib import Path
from unittest import mock
from urllib.parse import urlencode

from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from .models import ChatSettings

TOKEN = "123:test"
OWNER = 1
USER = 2
CHANNEL = -100500


def init_data(user_id: int, token: str = TOKEN, age: int = 0) -> str:
    pairs = {"auth_date": str(int(time.time()) - age), "user": json.dumps({"id": user_id, "first_name": "T"})}
    check = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    pairs["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(pairs)


class SettingsApiTests(TestCase):
    def setUp(self):
        cache.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.channels = Path(self.tmp.name) / "channels.json"
        self.channels.write_text(json.dumps({str(CHANNEL): {"last": 1}}))
        self.override = override_settings(BOT_TOKEN=TOKEN, ALLOWED_IDS={OWNER}, INTERNAL_TOKEN="secret",
                                          CHANNELS_FILE=self.channels)
        self.override.enable()
        self.client = APIClient()
        patcher = mock.patch("prefs.telegram.call", side_effect=self.fake_telegram)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.admins = set()

    def tearDown(self):
        self.override.disable()
        self.tmp.cleanup()

    def fake_telegram(self, method, **params):
        if method == "getChat":
            return {"title": "Мой канал"}
        if method == "getChatMember":
            return {"status": "administrator" if params["user_id"] in self.admins else "member"}
        return None

    def as_user(self, user_id: int):
        self.client.credentials(HTTP_X_INIT_DATA=init_data(user_id))

    def test_requires_valid_init_data(self):
        self.assertEqual(self.client.get("/api/me").status_code, 401)
        self.client.credentials(HTTP_X_INIT_DATA=init_data(USER, token="999:other"))
        self.assertEqual(self.client.get("/api/me").status_code, 401)
        self.client.credentials(HTTP_X_INIT_DATA=init_data(USER, age=8 * 86400))
        self.assertEqual(self.client.get("/api/me").status_code, 401)

    def test_regular_user_sees_only_private_chat(self):
        self.as_user(USER)
        chats = self.client.get("/api/me").json()["chats"]
        self.assertEqual([c["id"] for c in chats], [USER])
        self.assertTrue(chats[0]["settings"]["summary"])

    def test_owner_and_channel_admin_see_channel(self):
        self.as_user(OWNER)
        self.assertEqual([c["title"] for c in self.client.get("/api/me").json()["chats"]], ["Личные сообщения", "Мой канал"])
        self.admins.add(USER)
        self.as_user(USER)
        self.assertEqual(len(self.client.get("/api/me").json()["chats"]), 2)

    def test_patch_own_settings(self):
        self.as_user(USER)
        r = self.client.patch(f"/api/chats/{USER}/settings", {"summary": False, "language": "uk"}, format="json")
        self.assertEqual(r.status_code, 200)
        saved = ChatSettings.objects.get(chat_id=USER)
        self.assertFalse(saved.summary)
        self.assertEqual(saved.language, "uk")
        self.assertEqual(saved.updated_by, USER)

    def test_rejects_bad_values_and_foreign_chats(self):
        self.as_user(USER)
        self.assertEqual(self.client.patch(f"/api/chats/{USER}/settings", {"language": "de"}, format="json").status_code, 400)
        self.assertEqual(self.client.patch(f"/api/chats/{CHANNEL}/settings", {"summary": False}, format="json").status_code, 404)
        self.assertEqual(self.client.get("/api/chats/777/settings").status_code, 404)

    def test_owner_changes_channel(self):
        self.as_user(OWNER)
        r = self.client.patch(f"/api/chats/{CHANNEL}/settings", {"send_media": False}, format="json")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(ChatSettings.objects.get(chat_id=CHANNEL).title, "Мой канал")

    def test_internal_endpoint(self):
        ChatSettings.objects.create(chat_id=CHANNEL, music=False)
        self.assertEqual(self.client.get(f"/api/internal/settings/{CHANNEL}").status_code, 403)
        r = self.client.get(f"/api/internal/settings/{CHANNEL}", HTTP_X_INTERNAL_TOKEN="secret")
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.json()["music"])
        self.assertTrue(self.client.get("/api/internal/settings/5", HTTP_X_INTERNAL_TOKEN="secret").json()["send_media"])
