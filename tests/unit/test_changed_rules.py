"""Change every field of every rule on purpose, and look for a GO.

Each rule here is broken by the deploy, so the answer must never be GO, whatever a typing
mistake does to the rule. The idea is from a comment on the article about version 0.8.
"""
import subprocess

import pytest

import checks.incident_check as incident_check

DAYS = "monday, tuesday, wednesday, thursday, friday, saturday, sunday"
# type: (fields, options of the check, values that really switch the rule off)
RULES = {
    "min_replicas": ({"value": "4"}, [], {("value", "1")}),
    "image_tag": ({"block_latest": "true"}, [], set()),
    "min_pass_rate": ({"value": "100"}, [], {("value", "0")}),
    "security_scan": ({"block_on": "CRITICAL", "max_high": "0", "required": "true"}, [], {("required", "false"), ("required", "no")}),
    "deploy_window": ({"block_days": DAYS, "block_after": "00:00", "timezone": "UTC"}, [], set()),
    "dependency": ({"url": "http://127.0.0.1:9/", "name": "api", "timeout": "1"}, [], set()),
    "env_check": ({"required_vars": "NOPE_A, NOPE_B"}, [], set()),
    "blast_radius": ({"max_lines": "1", "max_files": "1", "block_days": DAYS}, ["--base", "HEAD~1"], set()),
    "custom_command": ({"run": "exit 1", "name": "c", "timeout": "5"}, [], {("run", "true")}),
}


def misspelled(word):
    return {word[:-1], word[1:], word + "s", word.replace("_", "-"), word.upper()} - {word}


def changed(kind, fields):
    """Yield (what was changed, lines of the rule)."""
    def lines(fields, kind=kind, key="type"):
        return [f"{key}: {kind}", *(f"{k}: {v}" for k, v in fields)]

    everything = list(fields.items())
    yield ("nothing", ""), lines(everything)
    yield ("type", "deleted"), lines(everything)[1:]
    for key in sorted(misspelled("type")):
        yield ("key", key), lines(everything, key=key)
    for other in [*sorted(misspelled(kind)), "", "null", f"[{kind}]", "7"]:
        yield ("type", other), lines(everything, kind=other)
    for field, value in everything:
        others = [pair for pair in everything if pair[0] != field]
        yield (field, "deleted"), lines(others)
        for key in sorted(misspelled(field)):
            yield (field, f"key {key}"), lines([*others, (key, value)])
        for other in ("", '""', "null", "~", "[]", "{}", f"[{value}]", "{a: b}", "abc", "-1", "0", "false", "no", "true", "1e9",
                      f'"{value}"', f"'{value} '", f"{value}  # note", f"{value}x", ".inf", ".nan"):
            yield (field, other), lines([*others, (field, other)])


@pytest.mark.parametrize("kind", RULES)
def test_a_changed_rule_never_says_go(kind, strict_check, incident, manifest, tests_xml, tmp_path, monkeypatch):
    fields, options, switched_off = RULES[kind]
    monkeypatch.setattr(incident_check, "ping", lambda *args, **kwargs: (False, "does not answer"))
    # The other checks pass, so a rule that gets lost would be seen as GO.
    (tmp_path / ".graveyard.yml").write_text("checks: {k8s: {min_replicas: 1, block_latest: false}, tests: {min_pass_rate: 0}}", encoding="utf-8")
    if kind == "blast_radius":
        for text in ("1\n", "x\n" * 50):
            for name in ("a", "b"):
                (tmp_path / name).write_text(text, encoding="utf-8")
            for command in (["init", "-q"], ["add", "a", "b"], ["commit", "-q", "-m", "x"]):
                subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *command], check=True)
    options = [*options, "--k8s-dir", manifest(("shop/web:1.2.3", "shop/web:latest")), "--tests", tests_xml(10, failures=1)]
    incident("- type: env_check\n  required_vars: PATH", name="other")  # a second rule that is fine
    wrong = []
    for change, lines in changed(kind, fields):
        incident("- " + "\n  ".join(lines), name="one")
        if (strict_check(*options)[1] == "GO") != (change in switched_off):
            wrong.append(change)
    assert wrong == []
