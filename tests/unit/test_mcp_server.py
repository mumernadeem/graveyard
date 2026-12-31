"""
Tests for `graveyard mcp`, the MCP server used by AI agents.
"""
import json
import os
import subprocess
import sys

import pytest

CLI_DIR = os.path.join(os.path.dirname(__file__), "..", "..", "src", "cli")
sys.path.insert(0, CLI_DIR)

import mcp_server
from conftest import DEPLOYMENT


def call(name, arguments=None, allow_commands=False):
    reply = mcp_server.handle_message(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
         "params": {"name": name, "arguments": arguments or {}}},
        allow_commands,
    )
    result = reply["result"]
    text = result["content"][0]["text"]
    return result["isError"], text if result["isError"] else json.loads(text)


@pytest.fixture
def project(tmp_path, monkeypatch):
    """A project with a good manifest and no incidents yet."""
    root = tmp_path / "project"
    (root / "incidents").mkdir(parents=True)
    (root / ".graveyard.yml").write_text("project: demo\nenvironment: staging\n", encoding="utf-8")
    (root / "app.yaml").write_text(DEPLOYMENT, encoding="utf-8")
    monkeypatch.chdir(root)
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    return root


def add_incident(project, rules):
    (project / "incidents" / "one.md").write_text(
        f"# Incident: Bad Migration\n# Severity: P1\n\n```graveyard\n{rules}\n```\n", encoding="utf-8")


def test_initialize_negotiates_version():
    def version(v):
        return mcp_server.handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                          "params": {"protocolVersion": v}})["result"]["protocolVersion"]
    assert version("2024-11-05") == "2024-11-05"
    assert version("1999-01-01") == mcp_server.SUPPORTED_PROTOCOLS[0]


def test_notifications_get_no_reply_and_unknown_methods_fail():
    assert mcp_server.handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    assert mcp_server.handle_message({"jsonrpc": "2.0", "id": 1, "method": "nope"})["error"]["code"] == -32601
    assert mcp_server.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": [1]})["error"]["code"] == -32602


def test_rules_are_traced_to_their_incident(project):
    add_incident(project, "- type: min_replicas\n  value: 3")
    error, data = call("list_deploy_rules")
    assert not error and data["count"] == 1
    assert data["rules"][0]["incident"] == "Bad Migration"


def test_check_writes_a_decision_record(project):
    add_incident(project, "- type: min_replicas\n  value: 3")
    error, data = call("check_deploy", {"k8s_dir": "app.yaml"})
    assert not error and data["overall_decision"] == "GO"
    assert len(list((project / "deploy-records").iterdir())) == 1


def test_an_agent_that_gives_nothing_gets_no_go(project):
    assert call("check_deploy")[1]["overall_decision"] == "BLOCK"
    add_incident(project, "- type: min_replicas\n  value: 3")
    assert call("check_deploy")[1]["overall_decision"] == "BLOCK"


def test_mistakes_are_told_to_the_agent(project):
    add_incident(project, "- type: min_replica\n  value: 3")
    assert "unknown rule type" in call("list_deploy_rules")[1]["cannot_be_enforced"][0]["problem"]
    (project / ".graveyard.yml").write_text("checks: {test: {}}", encoding="utf-8")
    error, text = call("check_deploy", {"k8s_dir": "app.yaml"})
    assert error and "BLOCK" in text


def test_block_is_a_result_not_a_crash(project, monkeypatch):
    monkeypatch.delenv("GRAVEYARD_MISSING_VAR", raising=False)
    add_incident(project, "- type: env_check\n  required_vars: GRAVEYARD_MISSING_VAR")
    error, data = call("check_deploy")
    assert not error and data["overall_decision"] == "BLOCK"


def test_agent_cannot_run_commands_by_default(project):
    add_incident(project, '- type: custom_command\n  name: "probe"\n  run: "echo x > ran.txt"')
    error, data = call("check_deploy")
    assert not error and data["overall_decision"] == "CAUTION"
    assert not (project / "ran.txt").exists()

    error, data = call("check_deploy", allow_commands=True)
    assert not error and data["overall_decision"] == "GO"
    assert (project / "ran.txt").exists()


@pytest.mark.parametrize("arguments,reason", [
    ({"k8s_dir": ".."}, "inside the project"),
    ({"tests": "missing.xml"}, "not found"),
    ({"image": "--config=evil"}, "valid container image"),
    ({"k8s_dir": 5}, "must be a string"),
    ({"allow_commands": "true"}, "unknown argument"),
    ({"base": "--output=x"}, "valid commit"),
])
def test_bad_arguments_are_refused(project, arguments, reason):
    error, text = call("check_deploy", arguments)
    assert error and reason in text


def test_draft_never_writes_or_reads_files(project):
    (project / "secret.txt").write_text("token-12345", encoding="utf-8")
    before = sorted(os.listdir(project))
    error, data = call("draft_incident_rules", {"incident": "secret.txt"})
    assert not error and "token-12345" not in data["draft_markdown"]
    assert sorted(os.listdir(project)) == before


def test_crash_is_never_reported_as_a_pass(project, monkeypatch):
    def boom(*_):
        raise RuntimeError("boom")
    monkeypatch.setitem(mcp_server.HANDLERS, "check_deploy", boom)
    error, text = call("check_deploy")
    assert error and "BLOCK" in text


def test_stdio_session_end_to_end(project):
    add_incident(project, "- type: min_replicas\n  value: 3")
    messages = [
        '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18"}}',
        '{"jsonrpc":"2.0","method":"notifications/initialized"}',
        "not json",
        '{"jsonrpc":"2.0","id":2,"method":"tools/list"}',
        '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"check_deploy","arguments":{"k8s_dir":"app.yaml"}}}',
        '{"jsonrpc":"2.0","id":4,"method":"ping"}',
    ]
    proc = subprocess.run([sys.executable, os.path.join(CLI_DIR, "graveyard.py"), "mcp"],
                          input="\n".join(messages) + "\n", capture_output=True, text=True,
                          encoding="utf-8", timeout=60)
    replies = [json.loads(line) for line in proc.stdout.splitlines()]
    assert proc.returncode == 0
    assert [r["id"] for r in replies] == [1, None, 2, 3, 4]
    assert len(replies[2]["result"]["tools"]) == 3
    assert '"overall_decision": "GO"' in replies[3]["result"]["content"][0]["text"]
