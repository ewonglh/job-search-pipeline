"""Send messages through a Telegram bot. The token comes from the environment only."""
import json
import os
import re

from jobpipe.adapters import FAIL, PASS, AdapterError
from jobpipe.adapters.notify.protocol import Notifier, post_json

TOKEN_ENV = "JOBPIPE_TELEGRAM_TOKEN"
TOKEN_RE = re.compile(r"[0-9]+:[A-Za-z0-9_-]+")
API = "https://api.telegram.org"
MAX_TEXT = 4096


class TelegramNotifier(Notifier):
    name = "telegram"

    def _settings(self):
        token = os.environ.get(TOKEN_ENV, "").strip()
        if not token:
            raise AdapterError("$%s is not set" % TOKEN_ENV)
        if not TOKEN_RE.fullmatch(token):
            raise AdapterError("$%s does not look like a bot token" % TOKEN_ENV)
        if not self.config["notify.chat_id"]:
            raise AdapterError("set notify.chat_id in config.yaml, in quotes")
        return token, self.config["notify.chat_id"]

    def check(self):
        try:
            self._settings()
        except AdapterError as exc:
            return [(FAIL, "notify", "telegram: %s" % exc)]
        return [(PASS, "notify", "telegram: token and chat set; not contacted")]

    def send(self, title, body=""):
        token, chat = self._settings()
        text = title + ("\n" + body if body else "")
        # No parse_mode: a company name must not be read as markup.
        answer = post_json("%s/bot%s/sendMessage" % (API, token),
                           {"chat_id": chat, "text": text[:MAX_TEXT]})
        try:
            delivered = json.loads(answer.decode("utf-8")).get("ok") is True
        except (ValueError, AttributeError):
            delivered = False
        if not delivered:
            raise AdapterError("Telegram did not accept the message")
