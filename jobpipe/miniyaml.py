"""Strict reader for the small YAML subset config.yaml uses (stdlib only).

Supported:

  * ``key: value`` mappings, nested by indenting with spaces
  * lists of scalars, as ``- item`` lines or inline ``[a, "b, c"]``
  * plain, 'single-quoted' and "double-quoted" (JSON escapes) strings
  * integers, decimals, ``true``/``false`` and ``null``/``~``/empty
  * whole-line comments, and trailing comments after a space

Everything else is an error with a line number, never a guess: tabs, duplicate
keys, lists of mappings, inline ``{}`` mappings, block text (``|``, ``>``),
anchors, aliases, tags, multiple documents and values that span lines. Dates
and ``yes``/``no`` stay strings. Quote a string that contains ``: `` or `` #``.
"""
import json
import re

KEY_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_-]*):(?:\s+(.*))?$")
INT_RE = re.compile(r"[+-]?(?:0|[1-9][0-9]*)$")
FLOAT_RE = re.compile(r"[+-]?(?:0|[1-9][0-9]*)\.[0-9]+$")
QUOTED_RE = re.compile(r'"(?:[^"\\]|\\.)*"|\'(?:[^\']|\'\')*\'')
RESERVED = tuple("&*!|>{}[]%@`,?")


class YamlError(ValueError):
    """The text is outside the supported subset."""

    def __init__(self, line, message):
        super().__init__("line %d: %s" % (line, message))


def _strip_comment(text):
    """Drop a trailing comment. ``#`` starts one only at the start or after a space."""
    pos = 0
    while pos < len(text):
        if text[pos] in "\"'" and (pos == 0 or text[pos - 1] in " [,"):
            quoted = QUOTED_RE.match(text, pos)
            if quoted:
                pos = quoted.end()
                continue
        if text[pos] == "#" and (pos == 0 or text[pos - 1].isspace()):
            return text[:pos].rstrip()
        pos += 1
    return text.rstrip()


def _scalar(text, line):
    if text[:1] in ("'", '"'):
        if not QUOTED_RE.fullmatch(text):
            raise YamlError(line, "malformed quoted string")
        if text[0] == "'":
            return text[1:-1].replace("''", "'")
        try:
            return json.loads(text)
        except ValueError:
            raise YamlError(line, "unsupported escape in double-quoted string") from None
    if text in ("", "~", "null"):
        return None
    if text in ("true", "false"):
        return text == "true"
    if INT_RE.match(text):
        return int(text)
    if FLOAT_RE.match(text):
        return float(text)
    if text.startswith(RESERVED) or text.startswith("- ") or text == "-":
        raise YamlError(line, "unsupported YAML syntax; quote the value if it is a string")
    if ": " in text or text.endswith(":"):
        raise YamlError(line, "quote a string that contains a colon and a space")
    return text


def _inline_list(text, line):
    if not text.endswith("]"):
        raise YamlError(line, "an inline list must close on the same line")
    body, items, pos = text[1:-1].strip(), [], 0
    while pos < len(body):
        quoted = QUOTED_RE.match(body, pos)
        end = quoted.end() if quoted else body.find(",", pos)
        end = len(body) if end == -1 else end
        item = body[pos:end].strip()
        if not item:
            raise YamlError(line, "empty item in inline list")
        items.append(_scalar(item, line))
        rest = body[end:].lstrip()
        if rest and not rest.startswith(","):
            raise YamlError(line, "expected a comma in inline list")
        pos = len(body) - len(rest[1:].lstrip()) if rest else len(body)
    return items


def _value(text, line):
    return _inline_list(text, line) if text.startswith("[") else _scalar(text, line)


def _lines(text):
    out = []
    for number, raw in enumerate(text.splitlines(), 1):
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        if "\t" in raw:
            raise YamlError(number, "tabs are not supported")
        body = _strip_comment(raw[indent:])
        if body == "---" and not out:
            continue
        if body in ("---", "..."):
            raise YamlError(number, "only one document is supported")
        out.append((number, indent, body))
    return out


def _is_item(body):
    return body == "-" or body.startswith("- ")


def _block(lines, pos, indent):
    """Parse the mapping or list whose lines sit at exactly ``indent``."""
    result = [] if _is_item(lines[pos][2]) else {}
    while pos < len(lines) and lines[pos][1] >= indent:
        number, found, body = lines[pos]
        if found != indent:
            raise YamlError(number, "unexpected indentation")
        if isinstance(result, list):
            if not _is_item(body):
                raise YamlError(number, "expected a '- item' line")
            item = body[1:].strip()
            if not item or KEY_RE.match(item):
                raise YamlError(number, "list items must be single values")
            result.append(_scalar(item, number))
            pos += 1
            continue
        match = KEY_RE.match(body)
        if not match:
            raise YamlError(number, "expected 'key: value'")
        key, value = match.group(1), (match.group(2) or "").strip()
        if key in result:
            raise YamlError(number, "duplicate key '%s'" % key)
        pos += 1
        if not value and pos < len(lines) and lines[pos][1] > indent:
            result[key], pos = _block(lines, pos, lines[pos][1])
        elif not value and pos < len(lines) and lines[pos][1] == indent \
                and _is_item(lines[pos][2]):
            raise YamlError(lines[pos][0], "indent list items under their key")
        else:
            result[key] = _value(value, number)
    return result, pos


def parse(text):
    """Return the top-level mapping, or raise YamlError."""
    lines = _lines(text.lstrip("\ufeff"))
    if not lines:
        return {}
    if lines[0][1] != 0:
        raise YamlError(lines[0][0], "top-level keys must not be indented")
    result, _ = _block(lines, 0, 0)
    if not isinstance(result, dict):
        raise YamlError(lines[0][0], "expected 'key: value' at the top level")
    return result
