"""
Rules from past incidents.

An incident is a Markdown file with one or more blocks like this:

    ```graveyard
    - type: min_replicas
      value: 3
    ```

Every rule must be proven: it passes, or it blocks the deploy. A rule that cannot
be read, or that needs information nobody gave, blocks too.
"""
import datetime
import json
import os
import re
import signal
import subprocess
import tempfile
import textwrap

from checks.dependency_check import ping
from checks.k8s_check import image_problem, moving_images, too_few_replicas
from checks.security_check import broken_limits
from checks.test_check import rate_reached, summary
from fileio import read_text
from rules import RULE_TYPES, WEEK, RuleError, describe, parse_rules, read_rule

OLD_FORM = re.compile(r"^##[ \t]*Deploy Rules[ \t]*\n(.*?)(?=^##? |\Z)", re.MULTILINE | re.DOTALL | re.IGNORECASE)
# A rule, or the start of a graveyard block, that is still there after all blocks were read.
LEFT_OVER = re.compile(rf"^[ \t>*-]*type:[ \t]*[\"']?(?:{'|'.join(RULE_TYPES)})\b|^[ \t>*-]*(?:`{{3,}}|~{{3,}}).*\bgraveyard\b",
                       re.MULTILINE | re.IGNORECASE)
BLOCK = re.compile(r"^[ \t]*```[ \t]*graveyard\b[^\n]*\n(.*?)^[ \t]*```[ \t]*$", re.MULTILINE | re.DOTALL | re.IGNORECASE)
# These rules need the result of another check, so that check must run.
NEEDS = {"min_pass_rate": "tests", "min_replicas": "k8s", "image_tag": "k8s", "security_scan": "security"}


# ─── Reading incidents ───────────────────────────────────────────────────

def parse_incident_file(path):
    """Read one incident. 'rules' are clean rules, 'errors' are reasons why a rule cannot be used."""
    content = read_text(path)
    incident = {"file": os.path.basename(path), "title": None, "date": None, "severity": None, "service": None,
                "rules": [], "errors": []}
    for line in content.split("\n"):
        match = re.match(r"#+\s*(Incident|Date|Severity|Service):\s*(.*)", line.strip())
        if match:
            key = {"Incident": "title"}.get(match[1], match[1].lower())
            incident[key] = incident[key] or match[2].strip() or None

    blocks, rest = BLOCK.findall(content), BLOCK.sub("", content)
    if not blocks:  # the old form: a list of rules below the heading "Deploy Rules"
        section = OLD_FORM.search(content)
        if section and re.search(r"^\s*- type:", section[1], re.MULTILINE):
            blocks, rest = [section[1]], OLD_FORM.sub("", content, count=1)
    if LEFT_OVER.search(rest):
        incident["errors"].append("there is a rule outside of a block. A block starts with ```graveyard and ends with ```")
    for block in blocks:
        try:
            raw_rules = parse_rules(textwrap.dedent(block))
        except RuleError as e:
            incident["errors"].append(str(e))
            continue
        for raw in raw_rules:
            try:
                incident["rules"].append(read_rule(raw))
            except RuleError as e:
                incident["errors"].append(str(e))
    return incident


def read_incidents(folder):
    """Read every incident below a folder, in a fixed order. The template and the README of the folder do not count."""
    paths = sorted(os.path.join(root, name) for root, _, names in os.walk(folder, followlinks=True)
                   for name in names if name.lower().endswith((".md", ".markdown"))
                   and not (root == folder and name.lower() in ("template.md", "readme.md")))
    incidents = []
    for path in paths:
        try:
            incidents.append(parse_incident_file(path))
        except (UnicodeDecodeError, OSError) as e:
            incidents.append({"file": os.path.basename(path), "title": None, "severity": None, "rules": [],
                              "errors": [f"the file cannot be read: {e}"]})
    return incidents


def checks_needed(incidents):
    """The other checks that must run because of these rules."""
    return {NEEDS[rule["type"]] for i in incidents for rule in i["rules"] if rule["type"] in NEEDS}


# ─── Size of the change ──────────────────────────────────────────────────

NO_ATTRIBUTES = "--attr-source=4b825dc642cb6eb9a060e54bf8d69288fbee4904"  # an empty folder in Git


def _git(*args):
    return subprocess.run(["git", *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)


def _find_base(base):
    """
    Return (commit to compare with, dots for git diff). Three dots: only the commits of a pull
    request. Two dots: everything that is different from the deployed commit.
    """
    if base:
        return base, ".."
    if os.environ.get("GITHUB_BASE_REF"):
        return f"origin/{os.environ['GITHUB_BASE_REF']}", "..."
    if os.environ.get("CI_MERGE_REQUEST_DIFF_BASE_SHA"):
        return os.environ["CI_MERGE_REQUEST_DIFF_BASE_SHA"], "..."
    before = os.environ.get("CI_COMMIT_BEFORE_SHA")
    if os.environ.get("GITHUB_EVENT_NAME") == "push":
        try:
            with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as f:
                before = json.load(f)["before"]
        except (KeyError, OSError, ValueError):
            return None, ""
    return (before, "..") if before and before.strip("0") else (None, "")  # only zeros: a new branch


def changed_size(base=None):
    """Return ({'files': n, 'lines': n}, None) or (None, reason)."""
    base, dots = _find_base(base)
    if not base:
        return None, "it is not clear which commits are new. Give the last deployed commit with --base"
    try:
        known, head = _git("rev-parse", "--verify", "--quiet", f"{base}^{{commit}}"), _git("rev-parse", "HEAD")
        shared = _git("merge-base", base, "HEAD") if dots == "..." else known
        if known.returncode != 0 or shared.returncode != 0:
            return None, f"git cannot compare with {base}. In CI, fetch the full history (fetch-depth: 0)"
        if shared.stdout.strip() == head.stdout.strip():
            return None, f"{base} is or contains this commit, so nothing is new. Give the last deployed commit with --base"
        # Without the attributes of the repository, because "-diff" there would hide lines.
        proc = _git(NO_ATTRIBUTES, "diff", "--numstat", f"{base}{dots}HEAD", "--")
        if proc.returncode == 129:  # an old Git does not know this option
            proc = _git("diff", "--numstat", f"{base}{dots}HEAD", "--")
            if re.search(r"^-\t", proc.stdout, re.MULTILINE):
                return None, "this Git cannot count the lines of every file. Use Git 2.41 or newer"
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, f"git does not work here: {e}"
    if proc.returncode != 0:
        return None, f"git cannot compare with {base}: {proc.stderr.strip()[:100]}"
    rows = [line.split("\t") for line in proc.stdout.splitlines() if line.strip()]
    # Binary files have "-" instead of a number of lines. They still count as files.
    return {"files": len(rows), "lines": sum(int(n) for row in rows for n in row[:2] if n.isdigit())}, None


# ─── Checking one rule ───────────────────────────────────────────────────

def _dotenv():
    """The values in the file .env."""
    values = {}
    if os.path.exists(".env"):
        for line in read_text(".env").split("\n"):
            key, equals, value = line.strip().partition("=")
            key, value = re.sub(r"^export\s+", "", key).strip(), value.strip()
            quoted = re.match(r"(['\"])(.*?)\1", value)
            value = quoted[2] if quoted else re.sub(r"(^|\s)#.*", "", value)
            if equals and key and not key.startswith("#"):
                values[key] = value
    return values


def _run(rule):
    """Run a command. It stops at the first line that fails, and at the time limit with everything it started."""
    windows = os.name == "nt"
    if windows and "\n" in rule["run"].strip():
        return False, "Windows runs only the first line. Put the lines into a script"
    with tempfile.TemporaryFile() as output:  # a pipe would wait for programs in the background
        proc = subprocess.Popen(rule["run"] if windows else ["/bin/sh", "-e", "-c", rule["run"]], shell=windows,
                                stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
                                start_new_session=not windows)
        try:
            proc.wait(timeout=rule.get("timeout", 30))
        except subprocess.TimeoutExpired:
            if windows:
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
            else:
                os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
            return False, f"it did not finish in {rule.get('timeout', 30)} seconds"
        output.seek(0)
        text = output.read(2000).decode("utf-8", "replace").strip().split("\n")[0].strip()[:120]
    return proc.returncode == 0, "" if proc.returncode == 0 else f"exit code {proc.returncode} {text}".strip()


def check_rule(rule, facts, now=None):
    """
    Check one clean rule. Returns (status, reason). PASS is returned only if the rule
    was really checked. The reason is empty if there is nothing to add.

    facts: 'tests', 'k8s' and 'security' are the results of those checks, 'image' is
    the image to deploy, 'base' the commit to compare with. 'offline' and
    'allow_commands' switch off network calls and commands.
    """
    kind = rule["type"]
    now = now or datetime.datetime.now(datetime.timezone.utc)

    if kind == "deploy_window":
        if rule.get("timezone"):
            from zoneinfo import ZoneInfo
            now = now.astimezone(ZoneInfo(rule["timezone"]))
        today, clock = WEEK[now.weekday()], now.strftime("%H:%M")
        blocked = today in rule["block_days"] and clock >= rule.get("block_after", "00:00")
        return "FAIL" if blocked else "PASS", f"now it is {today} {clock} {rule.get('timezone', 'UTC')}"

    if kind == "min_pass_rate":
        tests = facts.get("tests") or {}
        if not tests.get("executed"):
            return "FAIL", "not proven: there are no usable test results (--tests)"
        good = rate_reached(tests, rule["value"])
        return "PASS" if good else "FAIL", summary(tests)

    if kind == "min_replicas":
        k8s = facts.get("k8s") or {}
        workloads = k8s.get("workloads") or []
        if k8s.get("unknown"):
            return "FAIL", f"not proven: this kind is not known: {', '.join(k8s['unknown'])}"
        if not any(w["replicas"] is not None for w in workloads):
            return "FAIL", "not proven: there is no usable manifest with replicas (--k8s-dir)"
        broken = too_few_replicas(workloads, rule["value"])
        return "FAIL" if broken else "PASS", "; ".join(broken)

    if kind == "image_tag":
        k8s, image = facts.get("k8s") or {}, facts.get("image")
        workloads = k8s.get("workloads") or []
        if k8s.get("unknown"):
            return "FAIL", f"not proven: this kind is not known: {', '.join(k8s['unknown'])}"
        if not workloads and not image:
            return "FAIL", "not proven: there is no image (--image) and no usable manifest (--k8s-dir)"
        broken = moving_images(workloads) + ([f"{image} ({image_problem(image)})"] if image and image_problem(image) else [])
        return "FAIL" if broken else "PASS", "; ".join(broken)

    if kind == "security_scan":
        counts = (facts.get("security") or {}).get("counts")
        if counts is None:
            if not rule.get("required", True):
                return "SKIP", "no scan, and the rule does not require one"
            return "FAIL", "not proven: no image was scanned (--image)"
        broken = broken_limits(counts, rule.get("block_on"), rule.get("max_high"))
        return "FAIL" if broken else "PASS", "; ".join(broken)

    if kind == "dependency":
        if facts.get("offline"):
            return "SKIP", "offline, nothing was asked"
        healthy, text, _ = ping(rule["url"], rule.get("timeout", 5))
        return "PASS" if healthy else "FAIL", text

    if kind == "custom_command":
        if not facts.get("allow_commands", True):
            return "WARN", "it was not run: a person must run it"
        good, text = _run(rule)
        return "PASS" if good else "FAIL", text

    if kind == "blast_radius":
        today = WEEK[now.weekday()]
        if "block_days" in rule and today not in rule["block_days"]:
            return "SKIP", f"not active on {today}"
        size, problem = changed_size(facts.get("base"))
        if problem:
            return "FAIL", f"not proven: {problem}"
        too_big = size["lines"] > rule.get("max_lines", size["lines"]) or size["files"] > rule.get("max_files", size["files"])
        return "FAIL" if too_big else "PASS", f"{size['lines']} lines in {size['files']} files"

    if kind == "env_check":
        try:
            values = _dotenv()
        except (UnicodeDecodeError, OSError) as e:
            return "FAIL", f"the file .env cannot be read, save it as UTF-8: {e}"
        from_file = [n for n in rule["required_vars"] if not os.environ.get(n, "").strip() and values.get(n, "").strip()]
        missing = [n for n in rule["required_vars"] if not os.environ.get(n, "").strip() and n not in from_file]
        if missing:
            return "FAIL", f"not set: {', '.join(missing)}"
        return "PASS", f"from the file .env: {', '.join(from_file)}" if from_file else ""

    return "FAIL", f"nobody knows how to check '{kind}'"


# ─── The whole check ─────────────────────────────────────────────────────

def enforce_rules(incidents, facts, now=None):
    """Check every rule of every incident. Each result names the incident it comes from."""
    results = []
    for incident in incidents:
        origin = {"source": incident.get("title") or incident["file"], "file": incident["file"],
                  "severity": incident.get("severity") or "-"}
        for error in incident.get("errors", []):
            results.append({"status": "FAIL", "rule": "A rule that cannot be enforced", "reason": error, **origin})
        for rule in incident["rules"]:
            try:
                status, reason = check_rule(rule, facts, now)
            except Exception as e:  # never let a crash look like a passed rule
                status, reason = "FAIL", f"the check crashed: {type(e).__name__}: {e}"
            results.append({"status": status, "rule": describe(rule), "reason": reason, **origin})
    return results


def run_incident_check(incidents, facts, now=None, settings=None):
    """Check all rules and sum them up. No rule at all blocks, because then the folder is probably wrong."""
    settings = settings or {"dir": "incidents", "required": True}
    results = enforce_rules(incidents, facts, now)
    without = sum(not i["rules"] and not i["errors"] for i in incidents)
    note = f" ({without} without rules)" if without else ""
    if not results:
        found = f"{len(incidents)} incidents{note}, no rules" if incidents else "No incidents found"
        if not settings["required"]:
            return {"status": "SKIP", "message": found, "enforced_rules": []}
        return {"status": "FAIL", "enforced_rules": [], "message":
                f"{found} in '{settings['dir']}'. If that is right, write 'required: false' below checks.incidents in the config"}
    count = {s: sum(r["status"] == s for r in results) for s in ("PASS", "FAIL", "WARN", "SKIP")}
    status = "FAIL" if count["FAIL"] else "WARN" if count["WARN"] else "PASS" if count["PASS"] else "SKIP"
    words = [f"{count[s]} {w}" for s, w in (("PASS", "passed"), ("FAIL", "broken"), ("WARN", "for a person"),
                                            ("SKIP", "not checked")) if count[s]]
    return {"status": status, "message": f"{len(incidents)} incidents{note}, {len(results)} rules: {', '.join(words)}",
            "enforced_rules": results}
