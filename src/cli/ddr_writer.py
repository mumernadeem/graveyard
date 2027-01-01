"""
Deploy Decision Records: a Markdown file about every check.

These are plain files. Anybody who can change the folder can change them. For an
audit, keep them somewhere else, for example as CI artifacts.
"""
import datetime
import getpass
import os
import re
import socket
import subprocess
import sys

FOLDER = "deploy-records"
ICONS = {"PASS": "✅", "FAIL": "❌", "WARN": "⚠️", "SKIP": "⏭️"}


def cell(text):
    """Text that cannot break a Markdown table."""
    return str(text).replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def _git(*args):
    try:
        proc = subprocess.run(["git", *args], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"
    return proc.stdout.strip() if proc.returncode == 0 and proc.stdout.strip() else "unknown"


def _origin():
    env = os.environ
    commit = env.get("GITHUB_SHA") or env.get("CI_COMMIT_SHA") or _git("rev-parse", "HEAD")
    branch = env.get("GITHUB_REF_NAME") or env.get("CI_COMMIT_REF_NAME") or _git("rev-parse", "--abbrev-ref", "HEAD")
    user = env.get("GITHUB_ACTOR") or env.get("GITLAB_USER_LOGIN")
    if not user:
        try:
            user = getpass.getuser()
        except (KeyError, OSError, ImportError):
            user = "unknown"
        user = f"{user}@{socket.gethostname()}"
    return commit[:12], branch, user


def results_as_markdown(results):
    """The tables for a record and for the summary page of GitHub."""
    lines = ["| Check | Result | Details |", "|---|---|---|"]
    lines += [f"| {name} | {ICONS[r['status']]} {r['status']} | {cell(r['message'])} |" for name, r in results.items()]
    rules = results.get("Incident Gates", {}).get("enforced_rules", [])
    if rules:
        lines += ["", "## Rules from incidents", "", "| Rule | Result | Reason | Incident | Severity |", "|---|---|---|---|---|"]
        lines += [f"| {cell(r['rule'])} | {ICONS[r['status']]} {r['status']} | {cell(r.get('reason', ''))} | "
                  f"{cell(r['source'])} | {cell(r['severity'])} |" for r in rules]
    return "\n".join(lines) + "\n"


def write_ddr(project, environment, decision, results, reason=""):
    """Write a record. Returns its path, or None with a message if it cannot be written."""
    now = datetime.datetime.now(datetime.timezone.utc)
    commit, branch, user = _origin()
    text = (f"# Deploy Decision Record: {cell(project)} → {cell(environment)}\n\n"
            f"- **Decision:** `{decision}`{' - ' + cell(reason) if reason else ''}\n"
            f"- **Date:** {now:%Y-%m-%dT%H:%M:%SZ}\n"
            f"- **Commit:** `{commit}` (branch `{cell(branch)}`)\n"
            f"- **Started by:** {cell(user)}\n\n## Checks\n\n{results_as_markdown(results)}")
    name = "-".join([now.strftime("%Y%m%d-%H%M%S"),
                     *(re.sub(r"[^A-Za-z0-9._]+", "-", str(p)).strip("-.")[:60] or "x" for p in (project, environment)),
                     decision.lower()])
    try:
        os.makedirs(FOLDER, exist_ok=True)
        for number in range(1000):  # two checks in the same second get two files
            path = os.path.join(FOLDER, f"{name}{f'-{number}' if number else ''}.md")
            try:
                with open(path, "x", encoding="utf-8", newline="\n") as f:
                    f.write(text)
                return path
            except FileExistsError:
                continue
    except OSError as e:
        print(f"The record could not be written: {e}", file=sys.stderr)
    return None
