"""Print messages. The default: needs no account and sends nothing anywhere."""
import sys

from jobpipe.adapters import PASS
from jobpipe.adapters.notify.protocol import Notifier


class StdoutNotifier(Notifier):
    name = "stdout"

    def check(self):
        return [(PASS, "notify", "stdout")]

    def send(self, title, body=""):
        print("notify: %s%s" % (title, "\n" + body if body else ""), file=sys.stdout)
