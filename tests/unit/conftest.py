import os
import sys

import pytest

CLI = os.path.join(os.path.dirname(__file__), "..", "..", "src", "cli")
sys.path.insert(0, CLI)

import graveyard  # noqa: E402
from config import DEFAULTS  # noqa: E402

DEPLOYMENT = """apiVersion: apps/v1
kind: Deployment
metadata:
  name: web
spec:
  replicas: 3
  template:
    spec:
      containers:
        - name: web
          image: shop/web:1.2.3
          resources: {limits: {memory: 128Mi}}
          livenessProbe: {tcpSocket: {port: 80}}
          readinessProbe: {tcpSocket: {port: 80}}
"""


@pytest.fixture(autouse=True)
def clean_place(tmp_path, monkeypatch):
    """Every test starts in an empty folder, without the variables of a CI system."""
    monkeypatch.chdir(tmp_path)
    for name in list(os.environ):
        if name.startswith(("GITHUB_", "CI_", "GITLAB_", "GRAVEYARD_")):
            monkeypatch.delenv(name)


@pytest.fixture
def incident(tmp_path):
    """Write an incident with these rules."""
    def write(rules, name="one"):
        (tmp_path / "incidents").mkdir(exist_ok=True)
        path = tmp_path / "incidents" / f"{name}.md"
        path.write_text(f"# Incident: Story {name}\n# Severity: P1\n\n```graveyard\n{rules}\n```\n", encoding="utf-8")
        return path
    return write


@pytest.fixture
def tests_xml(tmp_path):
    def write(tests, failures=0, skipped=0, name="results.xml"):
        path = tmp_path / name
        path.write_text(f'<testsuite tests="{tests}" failures="{failures}" errors="0" skipped="{skipped}"/>', encoding="utf-8")
        return str(path)
    return write


@pytest.fixture
def manifest(tmp_path):
    """Write a good Deployment, changed by (old text, new text) pairs."""
    def write(*changes, extra=""):
        text = DEPLOYMENT
        for old, new in changes:
            assert old in text
            text = text.replace(old, new)
        path = tmp_path / "app.yaml"
        path.write_text(text + extra, encoding="utf-8")
        return str(path)
    return write


@pytest.fixture
def check(strict_check, tmp_path, monkeypatch):
    """Like strict_check, but without a folder for incidents, this is no reason to block. For tests of the other checks."""
    def run(*args):
        if not (tmp_path / "incidents").exists():
            monkeypatch.setitem(DEFAULTS["checks"]["incidents"], "required", False)
        return strict_check(*args)
    return run


@pytest.fixture
def strict_check(capsys):
    """Run `graveyard check` like a person does. Returns (exit code, decision, printed text)."""
    def run(*args):
        with pytest.raises(SystemExit) as end:
            graveyard.main(["check", *args])
        out = capsys.readouterr()
        text = out.out + out.err
        found = [d for d in ("GO", "CAUTION", "BLOCK") if f"\n  {d}: " in text]
        return end.value.code, found[0] if found else None, text
    return run
