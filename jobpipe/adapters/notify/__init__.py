"""Where short progress messages go. Chosen by ``notify.kind`` in config.yaml."""
from jobpipe.adapters.notify.stdout import StdoutNotifier
from jobpipe.adapters.notify.telegram import TOKEN_ENV, TelegramNotifier
from jobpipe.adapters.notify.webhook import URL_ENV, WebhookNotifier

ADAPTERS = {"stdout": StdoutNotifier, "webhook": WebhookNotifier, "telegram": TelegramNotifier}
# Kept from agent processes.
SECRET_ENV = (TOKEN_ENV, URL_ENV)


def get(config):
    return ADAPTERS[config["notify.kind"]](config)
