"""Replaceable edges of the pipeline: approval, agents and notifications.

Each package has a ``protocol`` and one module per choice in config.yaml. An
adapter's ``check(config)`` returns the ``jobpipe doctor`` lines for it, as
(status, name, detail).
"""
PASS, WARN, FAIL = "pass", "warn", "FAIL"


class AdapterError(RuntimeError):
    """The adapter refused the request or could not finish it."""
