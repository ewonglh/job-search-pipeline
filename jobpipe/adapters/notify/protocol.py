"""The notifier interface and the HTTP request the remote ones share."""
import abc
import json
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from jobpipe.adapters import AdapterError

TIMEOUT = 10


class Notifier(abc.ABC):
    name = ""

    def __init__(self, config):
        self.config = config

    @abc.abstractmethod
    def check(self):
        """Return doctor lines. Sends nothing."""

    @abc.abstractmethod
    def send(self, title, body=""):
        """Deliver one message, or raise AdapterError without any secret in it."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would turn the POST into a GET, possibly for another host."""

    def redirect_request(self, *args, **kwargs):
        return None


def check_url(url):
    """Return ``url`` when it is a usable http(s) address."""
    try:
        parts = urlsplit(url)
        usable = parts.scheme in ("http", "https") and parts.hostname and "@" not in parts.netloc
    except ValueError:
        usable = False
    if not usable:
        raise AdapterError("the URL must be http or https, with a host and no credentials")
    return url


def post_json(url, payload):
    """POST ``payload`` and return the response body. Errors never repeat the URL."""
    request = urllib.request.Request(
        check_url(url), data=json.dumps(payload).encode("utf-8"), method="POST",
        headers={"Content-Type": "application/json", "User-Agent": "jobpipe"})
    try:
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=TIMEOUT) as response:
            return response.read(65536)
    except urllib.error.HTTPError as exc:
        exc.close()
        raise AdapterError("the server answered HTTP %d" % exc.code) from None
    except Exception as exc:  # http.client and ssl raise types of their own
        raise AdapterError("could not send: %s" % type(exc).__name__) from None
