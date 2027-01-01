"""The website shows saved answers. They must be what Graveyard really says.

After a change, write them again: python tests/unit/test_site.py
"""
import json
import pathlib
import re
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
SITE = ROOT / "site"
EXAMPLES = SITE / "examples.json"


def ask(example):
    """Do the same as site/worker.js. Return (output, answer)."""
    with tempfile.TemporaryDirectory() as folder:
        work = pathlib.Path(folder)
        (work / "incidents").mkdir()
        (work / ".graveyard.yml").write_text("project: checkout\nenvironment: production\n", encoding="utf-8")
        options = ["check"]
        if example["incident"].strip():
            (work / "incidents/incident.md").write_text(example["incident"], encoding="utf-8")
        if example["manifest"].strip():
            (work / "deploy.yaml").write_text(example["manifest"], encoding="utf-8")
            options += ["--k8s-dir", "deploy.yaml"]
        proc = subprocess.run([sys.executable, str(ROOT / "src/cli/graveyard.py"), *options], cwd=folder,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8")
    lines = [line for line in proc.stdout.splitlines() if not line.startswith("  Record: ")]
    answers = re.findall(r"^  (GO|CAUTION|BLOCK)\b", "\n".join(lines), re.MULTILINE)
    return "\n".join(lines).strip(), answers[-1] if answers else ""


def without_version(text):
    return re.sub(r"^Graveyard [0-9.]+:", "Graveyard:", text)


def test_the_saved_answers_are_real():
    for example in json.loads(EXAMPLES.read_text(encoding="utf-8")):
        output, answer = ask(example)
        assert (answer, without_version(output)) == (example["answer"], without_version(example["output"])), example["name"]


def test_the_page_has_an_example_for_every_stone():
    known = {example["id"] for example in json.loads(EXAMPLES.read_text(encoding="utf-8"))}
    shown = set(re.findall(r'data-example="([^"]+)"', (SITE / "index.html").read_text(encoding="utf-8")))
    assert shown and shown <= known


def test_the_page_loads_every_file_that_the_check_needs():
    wanted = {str(p.relative_to(ROOT / "src/cli").with_suffix("")).replace("\\", "/") for p in (ROOT / "src/cli").rglob("*.py")}
    listed = set(re.findall(r'"([a-z0-9_/]+)"', (SITE / "worker.js").read_text(encoding="utf-8").split("FILES = [")[1].split("]")[0]))
    assert wanted - listed == {"__init__", "mcp_server", "incident_learner"}  # only for other commands


if __name__ == "__main__":
    data = json.loads(EXAMPLES.read_text(encoding="utf-8"))
    for item in data:
        item["output"], item["answer"] = ask(item)
        print(item["id"], item["answer"])
    EXAMPLES.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
