"""Exact OpenClaw builds reviewed for the queue runner interfaces."""


SUPPORTED_OPENCLAW_BUILDS = frozenset((
    "OpenClaw 2026.10.1 (e178c39)",
    "OpenClaw 2026.11.8 (2d4ab29)",
))


def _normalized_line(output):
    """Strip at most one terminal LF or CRLF, or reject non-text input."""
    if not isinstance(output, str):
        return None
    if output.endswith("\r\n"):
        return output[:-2]
    if output.endswith("\n"):
        return output[:-1]
    return output


def supports_version_output(output):
    """Accept an exact version line with at most one terminal LF or CRLF."""
    line = _normalized_line(output)
    return line is not None and line in SUPPORTED_OPENCLAW_BUILDS


def parse_supported_build(output):
    """Return the reviewed ``(version, commit)`` pair, or ``None``."""
    line = _normalized_line(output)
    if line is None or line not in SUPPORTED_OPENCLAW_BUILDS:
        return None
    version, separator, commit = line[len("OpenClaw "):].partition(" (")
    if not separator or not commit.endswith(")"):
        return None
    return version, commit[:-1]
