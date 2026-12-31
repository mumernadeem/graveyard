"""
Draft an incident file from a text.

This looks for a few clear words. It cannot understand an incident, so a person must
read the draft. It works offline and sends nothing anywhere.
"""
import datetime
import json
import os
import re

SEVERITY = {"p1": "P1", "sev1": "P1", "critical": "P1", "p2": "P2", "sev2": "P2", "p3": "P3", "sev3": "P3", "p4": "P4", "sev4": "P4"}


def _slugify(text):
    text = re.sub(r"[^\w\s-]", "", text.lower().strip())
    return re.sub(r"[\s_-]+", "-", text).strip("-")[:40].strip("-") or "incident"


def _has(pattern, text):
    return re.search(rf"\b(?:{pattern})\b", text, re.IGNORECASE) is not None


def draft_from_text(text):
    """Return title, date, severity, service, text, rules and notes for a person."""
    lines = [re.sub(r"^[#*\-=\s]+", "", line).strip() for line in text.strip().split("\n")]
    lines = [line for line in lines if line]

    def field(*names):
        for line in lines:
            match = re.match(rf"(?:{'|'.join(names)}):\s*(.+)", line, re.IGNORECASE)
            if match:
                return match[1].strip()
        return None

    date = re.search(r"\b(20\d\d)[-/](\d{1,2})[-/](\d{1,2})\b", text)
    severity = re.search(r"\b(p[1-4]|sev[1-4]|critical)\b", text, re.IGNORECASE)
    rules, notes = [], []

    if _has("friday", text) and _has(r"deploy\w*|releas\w*|shipp\w*|roll\w* out", text) and not _has(r"not (?:on )?(?:a )?friday", text):
        rules.append({"type": "deploy_window", "block_days": "friday", "block_after": "16:00"})
        notes.append("Friday was in the text. Was the day really a cause?")
    if _has(r"tests? (?:had |were |was )?(?:failed|failing|red)|(?:failed|failing|red) tests?|untested", text):
        rules.append({"type": "min_pass_rate", "value": 100})
    if _has(r"(?:single|one|only one|1) (?:pod|replica|instance)", text):
        rules.append({"type": "min_replicas", "value": 2})
    if _has(r"cve(?:-\d+-\d+)?|vulnerabilit(?:y|ies)|unscanned", text):
        rules.append({"type": "security_scan", "required": True, "block_on": "CRITICAL"})
    if re.search(r":latest\b|\blatest tag\b", text, re.IGNORECASE):
        rules.append({"type": "image_tag", "block_latest": True})
    if _has(r"migration|alter table|schema change", text):
        notes.append("A database change was in the text. If you have a script that checks it, add it as a custom_command.")
    for url in re.findall(r"https?://[^\s)\]\"'>]+", text):
        if re.search(r"/(?:healthz?|status|ready|readyz|livez|ping)\b", url):
            rules.append({"type": "dependency", "url": url.rstrip(".,;")})
            break
    missing = re.findall(r"\b[A-Z][A-Z0-9]*_[A-Z0-9_]+\b", text)
    if missing and _has(r"env(?:ironment)? var\w*|not set|missing", text):
        rules.append({"type": "env_check", "required_vars": ", ".join(dict.fromkeys(missing))})
    if not rules:
        notes.append("No rule was found. Write one only if it would have stopped exactly this incident.")
    return {
        "title": field("incident", "title") or (lines[0][:100] if lines else "What broke"),
        "date": f"{date[1]}-{int(date[2]):02d}-{int(date[3]):02d}" if date else datetime.date.today().isoformat(),
        "severity": SEVERITY.get(severity[1].lower(), "P2") if severity else "P2",
        "service": field("service", "app", "component") or "unknown",
        "what_happened": "\n".join(lines) or "Describe it here.",
        "rules": rules, "notes": notes,
    }


def format_postmortem_markdown(data):
    """Write a draft as an incident file that Graveyard can read."""
    block = []
    for rule in data.get("rules", []):
        block.append(f"- type: {rule['type']}")
        block += [f"  {key}: {json.dumps(value)}" for key, value in rule.items() if key != "type"]
    rules = "\n".join(block) or "# no rule yet"
    # A code fence in the text would close our own block too early.
    story = str(data.get("what_happened", "")).replace("```", "'''")
    return (f"# Incident: {data.get('title', 'What broke')}\n# Date: {data.get('date', '')}\n"
            f"# Severity: {data.get('severity', 'P2')}\n# Service: {data.get('service', 'unknown')}\n\n"
            f"## What happened\n\n{story}\n\n## Root cause\n\nWrite it here.\n\n"
            f"## Deploy rules\n\n```graveyard\n{rules}\n```\n")


def save_draft(data, path=None, folder="incidents"):
    """Save a draft without overwriting a file. Returns the path."""
    path = path or os.path.join(folder, f"{data['date']}-{_slugify(data['title'])}.md")
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "x", encoding="utf-8", newline="\n") as f:
        f.write(format_postmortem_markdown(data))
    return path
