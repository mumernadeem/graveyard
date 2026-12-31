"""
Reading files as text and as YAML.

Graveyard writes UTF-8. Files from older Windows programs can be CP1252 or UTF-16.
"""
import locale

import yaml


def read_text(path):
    """Read a text file with normal line ends. Raises UnicodeDecodeError if no encoding fits."""
    with open(path, "rb") as f:
        raw = f.read()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):  # "Unicode" in Notepad, and ">" in Windows PowerShell
        encodings = ["utf-16"]
    else:
        encodings = ["utf-8-sig", locale.getpreferredencoding(False), "cp1252"]
    first_error = None
    for encoding in encodings:
        try:
            text = raw.decode(encoding)
        except (UnicodeDecodeError, LookupError) as e:
            if isinstance(e, UnicodeDecodeError):
                first_error = first_error or e
            continue
        if "\0" in text:
            raise UnicodeDecodeError(encoding, raw, raw.index(0), raw.index(0) + 1, "this is not a text file")
        return text.replace("\r\n", "\n").replace("\r", "\n")
    raise first_error


class _NoDoubleKeys:
    """YAML itself would silently use the last one."""

    def compose_mapping_node(self, anchor):
        node, seen = super().compose_mapping_node(anchor), set()
        for key, _ in node.value:
            name = (key.tag, str(key.value))
            if name in seen and key.value != "<<":
                raise yaml.composer.ComposerError(None, None, f"'{key.value}' is there twice", key.start_mark)
            seen.add(name)
        return node


class PlainLoader(_NoDoubleKeys, yaml.SafeLoader):
    """Safe YAML. Refuses double keys, and leaves dates and '=' as text."""


for _tag in ("timestamp", "value"):
    PlainLoader.add_constructor(f"tag:yaml.org,2002:{_tag}", yaml.SafeLoader.construct_yaml_str)


class TextLoader(_NoDoubleKeys, yaml.BaseLoader):
    """Reads every value as text (YAML would turn 16:00 into 960). Refuses double keys."""


def why(error):
    """The useful part of a YAML error."""
    mark = getattr(error, "problem_mark", None)
    return f"{getattr(error, 'problem', None) or error}" + (f" (line {mark.line + 1})" if mark else "")
