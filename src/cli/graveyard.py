#!/usr/bin/env python3
"""
Graveyard: rules from past incidents, checked before every deploy.

Exit codes of `graveyard check`: 0 for GO and CAUTION, 1 for BLOCK, 2 if the check
could not start, for example because of a mistake in the config.
"""
import argparse
import json
import os
import shutil
import sys
import tempfile
import time

CLI_DIR = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, CLI_DIR)

try:
    import yaml  # noqa: F401
except ImportError:
    sys.exit("Graveyard needs PyYAML. Install Graveyard with pip, or run: pip install pyyaml")

from checks.cost_check import run_cost_check
from checks.dependency_check import run_dependency_check
from checks.incident_check import checks_needed, read_incidents, run_incident_check
from checks.k8s_check import run_k8s_check
from checks.security_check import run_security_check
from checks.test_check import run_test_check
from config import ConfigError, load_config
from ddr_writer import ICONS, results_as_markdown, write_ddr
from rules import describe
from version import VERSION

COLOURS = {"PASS": "\033[92m", "GO": "\033[92m", "WARN": "\033[93m", "CAUTION": "\033[93m",
           "FAIL": "\033[91m", "BLOCK": "\033[91m", "SKIP": "\033[2m"}


def paint(text, status):
    """Colour for a terminal, plain text everywhere else."""
    if not sys.stdout.isatty() or os.environ.get("NO_COLOR"):
        return text
    return f"{COLOURS[status]}{text}\033[0m"


# ─── The check ───────────────────────────────────────────────────────────

def decide(results):
    """
    Turn the results into GO, CAUTION or BLOCK, with a reason.
    GO needs at least one check that really ran. The cost estimate is not a check.
    """
    failed = [name for name, r in results.items() if r["status"] == "FAIL"]
    if failed:
        return "BLOCK", f"failed: {', '.join(failed)}"
    if not any(r["status"] in ("PASS", "WARN") for name, r in results.items() if name != "Cost Estimate"):
        return "BLOCK", "nothing was checked, so nothing is known about this deploy"
    warned = [name for name, r in results.items() if r["status"] == "WARN"]
    if warned:
        return "CAUTION", f"a person should look at: {', '.join(warned)}"
    skipped = [name for name, r in results.items() if r["status"] == "SKIP"]
    return "GO", f"not checked: {', '.join(skipped)}" if skipped else "every check passed"


def run_checks(config, tests=None, image=None, k8s_dir=None, base=None, offline=False, allow_commands=True, now=None):
    """Run every check that is switched on or needed by an incident. Returns the results."""
    settings = config["checks"]
    incidents = read_incidents(settings["incidents"]["dir"])
    needed = checks_needed(incidents)

    def run(name, check, *args):
        if settings[name]["enabled"]:
            return check(*args, settings[name])
        if name not in needed:
            return {"status": "SKIP", "message": "Switched off in the config"}
        # The incident needs facts from this check. Only its own rule decides about them, but
        # something that cannot be read still blocks.
        result = check(*args, settings[name])
        if any(key in result for key in ("executed", "workloads", "counts")):
            result.update(status="SKIP", message="Switched off in the config, used only for the rules of incidents")
        return result

    test_result = run("tests", run_test_check, tests)
    scan_result = run("security", run_security_check, image)
    k8s_result = run("k8s", run_k8s_check, k8s_dir)
    if offline:
        dependency_result = {"status": "SKIP", "message": "Offline, nothing was asked"}
    else:
        dependency_result = run("dependencies", run_dependency_check)
    facts = {"tests": test_result, "security": scan_result, "k8s": k8s_result, "image": image, "base": base,
             "offline": offline, "allow_commands": allow_commands}
    return {
        "Incident Gates": run_incident_check(incidents, facts, now, settings["incidents"]),
        "Tests": test_result, "Security": scan_result, "Kubernetes": k8s_result,
        "Dependencies": dependency_result, "Cost Estimate": run("cost", run_cost_check, k8s_result.get("workloads")),
    }


def tell_github(project, environment, decision, reason, results):
    """In GitHub Actions: set the output 'decision' and write the summary page."""
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write(f"decision={decision}\n")
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(f"## Graveyard: {decision}\n\n{project} → {environment}: {reason}\n\n{results_as_markdown(results)}\n")


def show(project, environment, decision, reason, results, record):
    print(f"\nGraveyard {VERSION}: {project} → {environment}\n")
    for name, result in results.items():
        print(f"  {ICONS[result['status']]} {paint(f'{name:<15}', result['status'])}{result['message']}")
        for rule in result.get("enforced_rules", []):
            reason_text = f" ({rule['reason']})" if rule["reason"] else ""
            print(f"       {ICONS[rule['status']]} {rule['rule']}{reason_text}")
            print(f"          because of: {rule['source']} [{rule['severity']}]")
    print(f"\n  {paint(decision, decision)}: {reason}")
    if record:
        print(f"  Record: {record}")
    print()


def cmd_check(args):
    """Run the check, write a record and return the exit code."""
    config, _ = load_config(args.config)
    if args.namespace:
        config["checks"]["k8s"]["namespace"] = args.namespace
    offline, allow_commands = getattr(args, "offline", False), getattr(args, "allow_commands", True)
    results = run_checks(config, args.tests, args.image, args.k8s_dir, getattr(args, "base", None), offline, allow_commands)
    decision, reason = decide(results)
    project, environment = config["project"], config["environment"]
    for result in results.values():
        result.pop("workloads", None)  # only for the other checks, and very long
        result.pop("unknown", None)
    record = write_ddr(project, environment, decision, results, reason)
    tell_github(project, environment, decision, reason, results)
    if args.output == "json":
        print(json.dumps({"project": project, "environment": environment, "timestamp": time.time(),
                          "overall_decision": decision, "reason": reason, "record": record, "checks": results}, indent=2))
    else:
        show(project, environment, decision, reason, results, record)
    return 1 if decision == "BLOCK" else 0


def cmd_demo(_args):
    """Check a bad deploy against three example incidents. No network, nothing in your folder."""
    folder = os.path.join(tempfile.mkdtemp(prefix="graveyard-demo-"), "project")
    shutil.copytree(os.path.join(CLI_DIR, "demo_data"), folder)
    before = os.getcwd()
    os.chdir(folder)
    try:
        cmd_check(argparse.Namespace(config="demo-config.yml", tests="test-results", k8s_dir="k8s", image=None,
                                     namespace=None, output="text", offline=True))
    finally:
        os.chdir(before)
    print(f"This was an example. Its files are in {folder}")
    print("Next: run 'graveyard init' in your own project.\n")
    return 0


# ─── Working with incidents ──────────────────────────────────────────────

def cmd_validate(args):
    """Read the config and every incident, and name every mistake."""
    errors, count = 0, 0
    try:
        config, found = load_config(args.config)
        print(f"✅ {args.config or '.graveyard.yml'}" if found else "⏭️  no .graveyard.yml, the defaults are used")
    except ConfigError as e:
        print(f"❌ {e}")
        return 1
    for incident in read_incidents(config["checks"]["incidents"]["dir"]):
        count += len(incident["rules"])
        errors += len(incident["errors"])
        icon = "❌" if incident["errors"] else "✅" if incident["rules"] else "⚠️ "
        print(f"{icon} {incident['file']}: {len(incident['rules'])} rules")
        for error in incident["errors"]:
            print(f"     {error}")
    print(f"\n{count} rules can be enforced, {errors} cannot." if errors else f"\n{count} rules, no mistakes.")
    return 1 if errors else 0


def cmd_rules(args):
    """List every rule with the incident it comes from."""
    folder = args.dir or load_config()[0]["checks"]["incidents"]["dir"]
    if not os.path.isdir(folder):
        print(f"The folder {folder} does not exist.", file=sys.stderr)
        return 2
    incidents = read_incidents(folder)
    for incident in incidents:
        print(f"\n{incident['title'] or incident['file']} [{incident['severity'] or '-'}] ({incident['file']})")
        for rule in incident["rules"]:
            print(f"  - {describe(rule)}")
        for error in incident["errors"]:
            print(f"  - cannot be enforced: {error}")
        if not incident["rules"] and not incident["errors"]:
            print("  - no rules")
    print(f"\n{sum(len(i['rules']) for i in incidents)} rules from {len(incidents)} incidents")
    return 0


def cmd_draft(args):
    """Draft an incident file from a text, for a person to finish."""
    from incident_learner import draft_from_text, format_postmortem_markdown, save_draft

    text = args.source
    if os.path.isfile(text):
        from fileio import read_text
        text = read_text(text)
    data = draft_from_text(text)
    print(format_postmortem_markdown(data))
    for note in data["notes"]:
        print(f"Note: {note}", file=sys.stderr)
    if args.save or args.out:
        folder = load_config()[0]["checks"]["incidents"]["dir"]
        print(f"Saved: {save_draft(data, args.out, folder)}. Read it, correct it, then run 'graveyard validate'.", file=sys.stderr)
    return 0


CONFIG_TEMPLATE = """# https://github.com/mumernadeem/graveyard
project: {project}
environment: production

checks:
  tests:
    min_pass_rate: 95
  k8s:
    min_replicas: 2
"""
INCIDENT_TEMPLATE = """# Incident: What broke
# Date: YYYY-MM-DD
# Severity: P1
# Service: name

## What happened

## Root cause

## Deploy rules

Which check would have stopped exactly this? If there is none, write no rule.

```graveyard
# - type: min_replicas
#   value: 2
```
"""


def cmd_init(_args):
    """Create a config and a template for incidents. Never overwrites a file."""
    os.makedirs("incidents", exist_ok=True)
    project = json.dumps(os.path.basename(os.getcwd()) or "my-app")
    for path, text in ((".graveyard.yml", CONFIG_TEMPLATE.replace("{project}", project)),
                       (os.path.join("incidents", "TEMPLATE.md"), INCIDENT_TEMPLATE)):
        try:
            with open(path, "x", encoding="utf-8", newline="\n") as f:
                f.write(text)
            print(f"✅ {path}")
        except FileExistsError:
            print(f"⏭️  {path} is already there")
    print("\nNext: copy the template for your last incident, then run 'graveyard validate'.")
    print("Add deploy-records/ to your .gitignore, so that local records are not committed.")
    return 0


# ─── Command line ────────────────────────────────────────────────────────

def given(text):
    """An empty value is nearly always a variable that is not set."""
    if not text.strip():
        raise argparse.ArgumentTypeError("the value is empty. Is a variable not set?")
    return text


def build_parser():
    parser = argparse.ArgumentParser(prog="graveyard", description="Rules from past incidents, checked before every deploy.")
    parser.add_argument("--version", action="version", version=f"graveyard {VERSION}")
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    check = commands.add_parser("check", help="check a deploy: GO, CAUTION or BLOCK")
    check.add_argument("--config", type=given, help="config file (default: .graveyard.yml)")
    check.add_argument("--tests", type=given, help="JUnit XML file or folder")
    check.add_argument("--k8s-dir", dest="k8s_dir", type=given, help="Kubernetes manifests, a file or a folder, already rendered")
    check.add_argument("--image", type=given, help="image to scan, needs Trivy")
    check.add_argument("--namespace", type=given, help="the namespace that the manifests must use")
    check.add_argument("--base", type=given, help="the last deployed commit, for blast_radius")
    check.add_argument("--output", choices=["text", "json"], default="text")
    check.set_defaults(run=cmd_check)

    commands.add_parser("demo", help="see a bad deploy being blocked").set_defaults(run=cmd_demo)
    commands.add_parser("init", help="create a config and an incident template").set_defaults(run=cmd_init)

    validate = commands.add_parser("validate", help="find mistakes in the config and the incidents")
    validate.add_argument("--config", help="config file (default: .graveyard.yml)")
    validate.set_defaults(run=cmd_validate)

    rules = commands.add_parser("rules", help="list all rules with their incidents")
    rules.add_argument("--dir", help="folder with incidents (default: the one from the config)")
    rules.set_defaults(run=cmd_rules)

    draft = commands.add_parser("learn", help="draft an incident file from a text")
    draft.add_argument("source", help="a file, or the text itself")
    draft.add_argument("--save", action="store_true", help="save the draft in the folder with incidents")
    draft.add_argument("--out", help="save the draft in this file")
    draft.set_defaults(run=cmd_draft)

    mcp = commands.add_parser("mcp", help="offer the check to AI agents (MCP over stdio)")
    mcp.add_argument("--allow-commands", action="store_true", help="let agents run custom_command rules (off by default)")
    mcp.set_defaults(run=cmd_mcp)
    return parser


def cmd_mcp(args):
    from mcp_server import serve
    return serve(allow_commands=args.allow_commands)


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):  # old Windows consoles cannot print the symbols
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    args = build_parser().parse_args(argv)
    try:
        sys.exit(args.run(args))
    except ConfigError as e:
        print(f"Graveyard stopped, this is not a GO: {e}", file=sys.stderr)
        sys.exit(2)
    except Exception as e:  # a crash must never look like an answer
        import traceback
        traceback.print_exc()
        print(f"Graveyard crashed, this is not a GO: {type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
