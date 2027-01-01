"""
The rule types that an incident can use, and the reader for rule blocks.

A rule that is not completely understood is an error, and an error blocks the
deploy. A gate that ignores a rule because of a typing mistake is worse than no
gate, because people trust it.
"""
import re

import yaml

from fileio import TextLoader, why

WEEK = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
SEVERITIES = ["LOW", "MEDIUM", "HIGH", "CRITICAL"]


class RuleError(ValueError):
    """A rule that cannot be enforced, with a message for the person who wrote it."""


def parse_rules(text):
    """Read the text of one rule block. Returns a list of rules as written."""
    try:
        data = yaml.load(text, Loader=TextLoader)  # noqa: S506 - creates only text, lists and dictionaries
    except (yaml.YAMLError, ValueError, RecursionError) as e:
        raise RuleError(f"the rule block is not valid YAML: {why(e)}") from e
    if data in (None, ""):
        return []
    if not isinstance(data, list):
        raise RuleError("the rule block must be a list, and every rule must start with '- type:'")
    return data


# ─── Readers for single values ───────────────────────────────────────────

def _text(value):
    if isinstance(value, (dict, list)) or not str(value).strip():
        raise RuleError("must be a text")
    return str(value).strip()


def _words(value):
    if isinstance(value, list):
        words = [_text(part) for part in value]
    else:
        words = [part.strip() for part in _text(value).split(",") if part.strip()]
    if not words:
        raise RuleError("must be a list, such as: A, B")
    return words


def _days(value):
    days = []
    for word in _words(value):
        word = word.lower()
        if word == "weekend":
            days += WEEK[5:]
        elif word in WEEK:
            days.append(word)
        elif word in [d[:3] for d in WEEK]:
            days.append(next(d for d in WEEK if d.startswith(word)))
        else:
            raise RuleError(f"'{word}' is not a day. Use names such as friday or weekend")
    return days


def _time(value):
    match = re.fullmatch(r"(\d{1,2}):(\d{2})", str(value).strip())
    if not match or int(match[1]) > 23 or int(match[2]) > 59:
        raise RuleError(f"'{value}' is not a time. Use 24 hours, such as 16:00")
    return f"{int(match[1]):02d}:{match[2]}"


def _timezone(value):
    from zoneinfo import ZoneInfo
    try:
        ZoneInfo(_text(value))
    except Exception:
        raise RuleError(f"the time zone '{value}' is not known here. Use a name such as Europe/Berlin") from None
    return str(value).strip()


def _number(least, most=None):
    def read(value):
        try:
            number = float(str(value).strip().rstrip("%"))
        except ValueError:
            number = None
        if number is None or number != number or number == float("inf") or number < least or (most is not None and number > most):
            raise RuleError(f"'{value}' must be a number from {least}" + (f" to {most}" if most is not None else ""))
        return int(number) if number == int(number) else number
    return read


def percent(value):
    """0.95 is nearly always a mistake for 95."""
    number = _number(0, 100)(value)
    if 0 < number <= 1:
        raise RuleError(f"'{value}' means {value} percent. Write 95, not 0.95")
    return number


def _whole(least):
    def read(value):
        number = _number(least)(value)
        if not isinstance(number, int):
            raise RuleError(f"'{value}' must be a whole number")
        return number
    return read


def _yes_no(value):
    text = str(value).strip().lower()
    if text not in ("true", "false", "yes", "no"):
        raise RuleError(f"'{value}' must be true or false")
    return text in ("true", "yes")


def _only_true(value):
    if not _yes_no(value):
        raise RuleError("a rule that allows everything is no rule. Remove it")
    return True


def _command(value):
    text = _text(value)
    if any(line.strip().startswith("!") for line in text.split("\n")[:-1]):
        raise RuleError("a line that starts with ! does not stop the command. Write: if COMMAND; then exit 1; fi")
    return text


def _severity(value):
    text = str(value).strip().upper()
    if text not in SEVERITIES:
        raise RuleError(f"'{value}' must be one of {', '.join(SEVERITIES)}")
    return text


def _url(value):
    text = _text(value)
    if not re.match(r"https?://[^/\s]", text):
        raise RuleError(f"'{value}' must start with http:// or https://")
    return text


# type: (fields that must be there, fields that may be there)
RULE_TYPES = {
    "deploy_window": ({"block_days": _days}, {"block_after": _time, "timezone": _timezone}),
    "min_pass_rate": ({"value": percent}, {}),
    "min_replicas": ({"value": _whole(1)}, {}),
    "dependency": ({"url": _url}, {"name": _text, "timeout": _number(0.1, 300)}),
    "image_tag": ({"block_latest": _only_true}, {}),
    "security_scan": ({}, {"required": _yes_no, "block_on": _severity, "max_high": _whole(0)}),
    "custom_command": ({"run": _command}, {"name": _text, "timeout": _number(1, 3600)}),
    "blast_radius": ({}, {"max_lines": _whole(0), "max_files": _whole(0), "block_days": _days}),
    "env_check": ({"required_vars": _words}, {}),
}
OTHER_NAMES = {"custom_command": {"command": "run"}, "env_check": {"required_var": "required_vars", "required": "required_vars"}}


def read_rule(raw):
    """Check one rule and return it with clean values. Raises RuleError with the reason."""
    if not isinstance(raw, dict) or "type" not in raw:
        raise RuleError("a rule needs a 'type'")
    kind = str(raw["type"]).strip()
    if kind not in RULE_TYPES:
        same = [t for t in RULE_TYPES if re.sub(r"[^a-z]", "", kind.lower()) == t.replace("_", "")]
        raise RuleError(f"unknown rule type '{kind}'" + (f" (did you mean '{same[0]}'?)" if same else ""))
    must, may = RULE_TYPES[kind]
    rule = {"type": kind}
    for key, value in raw.items():
        if key == "type":
            continue
        name = OTHER_NAMES.get(kind, {}).get(key, key)
        reader = must.get(name) or may.get(name)
        if not reader:
            raise RuleError(f"{kind} has no field '{key}'. Possible: {', '.join([*must, *may])}")
        if name in rule:
            raise RuleError(f"{kind}: '{name}' is there twice")
        try:
            rule[name] = reader(value)
        except RuleError as e:
            raise RuleError(f"{kind}: {key}: {e}") from None
    missing = [name for name in must if name not in rule]
    if missing:
        raise RuleError(f"{kind} needs '{missing[0]}'")
    if kind == "blast_radius" and "max_lines" not in rule and "max_files" not in rule:
        raise RuleError("blast_radius needs 'max_lines' or 'max_files'")
    return rule


def describe(rule):
    """One short sentence about a rule, for lists and records."""
    kind = rule["type"]
    if kind == "deploy_window":
        after = f" after {rule['block_after']} {rule.get('timezone', 'UTC')}" if "block_after" in rule else ""
        return f"No deploys on {', '.join(rule['block_days'])}{after}"
    if kind == "min_pass_rate":
        return f"At least {rule['value']}% of the tests pass"
    if kind == "min_replicas":
        return f"At least {rule['value']} replicas"
    if kind == "dependency":
        return f"{rule.get('name', rule['url'])} is healthy"
    if kind == "image_tag":
        return "No image with the tag latest or without a tag"
    if kind == "security_scan":
        limits = [f"nothing at {rule['block_on']} or above"] if "block_on" in rule else []
        limits += [f"at most {rule['max_high']} HIGH"] if "max_high" in rule else []
        return "The image is scanned" + (f": {', '.join(limits)}" if limits else "")
    if kind == "custom_command":
        return f"The command '{rule.get('name', rule['run'])}' succeeds"
    if kind == "blast_radius":
        limits = [f"{rule[k]} {k[4:]}" for k in ("max_lines", "max_files") if k in rule]
        days = f" on {', '.join(rule['block_days'])}" if "block_days" in rule else ""
        return f"At most {' and '.join(limits)} changed{days}"
    return f"Set for this check: {', '.join(rule['required_vars'])}"
