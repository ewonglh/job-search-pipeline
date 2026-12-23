"""POST ``{"title", "body", "text"}`` as JSON. ``text`` is what chat webhooks show."""
import os

from jobpipe.adapters import FAIL, PASS, AdapterError
from jobpipe.adapters.notify.protocol import Notifier, check_url, post_json

URL_ENV = "JOBPIPE_WEBHOOK_URL"


class WebhookNotifier(Notifier):
    name = "webhook"

    def _url(self):
        # The variable wins: it is the place for a URL that holds a secret.
        url = os.environ.get(URL_ENV) or self.config["notify.url"]
        if not url:
            raise AdapterError("set notify.url in config.yaml, or $%s" % URL_ENV)
        return check_url(url)

    def check(self):
        try:
            self._url()
        except AdapterError as exc:
            return [(FAIL, "notify", "webhook: %s" % exc)]
        return [(PASS, "notify", "webhook: URL set; not contacted")]

    def send(self, title, body=""):
        post_json(self._url(), {"title": title, "body": body,
                                "text": title + ("\n" + body if body else "")})
