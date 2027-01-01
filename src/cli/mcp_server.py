"""
Graveyard MCP server: deploy gates for AI coding agents.

`graveyard mcp` speaks the Model Context Protocol over stdio, so an agent such
as Claude Code can read the rules learned from past incidents and must pass the
same deploy check as a person. The agent can also skip it: this is a tool for the agent,
not a wall. Run the check in CI too.

An agent can write files, including incident files. Three limits follow from that:
  * `custom_command` rules run a shell command, so they are not run unless the
    server was started with --allow-commands. A skipped rule turns GO into CAUTION.
  * Paths must stay inside the project the server was started in.
  * draft_incident_rules returns text. It never writes a file or calls an API.
"""
import argparse
import contextlib
import io
import json
import os
import re
import sys

from checks.incident_check import read_incidents
from config import ConfigError, load_config
from incident_learner import draft_from_text, format_postmortem_markdown
from rules import describe
from version import VERSION

SUPPORTED_PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
SERVER_INFO = {"name": "graveyard", "version": VERSION}
IMAGE_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/:@-]*$")

TOOLS = [
    {
        "name": "list_deploy_rules",
        "description": (
            "List the deploy rules learned from past incidents in this project, each with the "
            "incident it came from. Read these before changing manifests or planning a deploy."
        ),
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "check_deploy",
        "description": (
            "Run the pre-deploy check and return GO, CAUTION or BLOCK with reasons. Writes a Deploy "
            "Decision Record. Do not deploy on BLOCK. On CAUTION, ask a person first."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "k8s_dir": {"type": "string", "description": "Kubernetes manifests, relative to the project"},
                "tests": {"type": "string", "description": "JUnit XML results, relative to the project"},
                "image": {"type": "string", "description": "Container image to scan, e.g. my-app:v1.2.3"},
                "base": {"type": "string", "description": "The last deployed commit, for the rule blast_radius"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "draft_incident_rules",
        "description": (
            "Look for clear words in an incident description and draft an incident file. It does not "
            "understand the incident. Returns text for a person to review and saves nothing."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {"incident": {"type": "string", "description": "What happened, in plain text"}},
            "required": ["incident"],
            "additionalProperties": False,
        },
    },
]


class ToolError(Exception):
    """A problem the agent can read and correct."""


def _inside_project(path, label):
    """Return path if it exists inside the working directory, else raise ToolError."""
    root = os.path.realpath(os.getcwd())
    full = os.path.realpath(os.path.join(root, path))
    try:
        inside = os.path.commonpath([root, full]) == root
    except ValueError:  # another drive on Windows
        inside = False
    if not inside:
        raise ToolError(f"{label} must be inside the project directory")
    if not os.path.exists(full):
        raise ToolError(f"{label} not found: {path}")
    return path


def list_deploy_rules(_arguments, _allow_commands):
    """Every rule, with its source incident."""
    config, _ = load_config()
    incidents = read_incidents(config["checks"]["incidents"]["dir"])
    rules = [{"rule": rule, "meaning": describe(rule), "incident": i["title"] or i["file"], "severity": i["severity"],
              "file": i["file"]} for i in incidents for rule in i["rules"]]
    broken = [{"file": i["file"], "problem": error} for i in incidents for error in i["errors"]]
    return {"count": len(rules), "rules": rules, "cannot_be_enforced": broken}


def check_deploy(arguments, allow_commands):
    """Run the same check as `graveyard check --output json`."""
    import graveyard

    image = arguments.get("image")
    if image and not IMAGE_PATTERN.match(image):
        raise ToolError("image is not a valid container image reference")
    if arguments.get("base") and not IMAGE_PATTERN.match(arguments["base"]):
        raise ToolError("base is not a valid commit or branch")

    args = argparse.Namespace(
        config=None,
        k8s_dir=_inside_project(arguments["k8s_dir"], "k8s_dir") if arguments.get("k8s_dir") else None,
        tests=_inside_project(arguments["tests"], "tests") if arguments.get("tests") else None,
        image=image,
        namespace=None,
        base=arguments.get("base"),
        output="json",
        allow_commands=allow_commands,
    )
    captured = io.StringIO()
    with contextlib.redirect_stdout(captured):
        graveyard.cmd_check(args)
    return json.loads(captured.getvalue())


def draft_incident_rules(arguments, _allow_commands):
    """Draft a postmortem with the offline heuristic engine."""
    text = arguments["incident"].strip()
    if not text:
        raise ToolError("incident is empty")
    data = draft_from_text(text)
    return {"rules": data["rules"], "notes": data["notes"], "draft_markdown": format_postmortem_markdown(data)}


HANDLERS = {
    "list_deploy_rules": list_deploy_rules,
    "check_deploy": check_deploy,
    "draft_incident_rules": draft_incident_rules,
}


def _call_tool(params, allow_commands):
    name = params.get("name")
    arguments = params.get("arguments") or {}
    try:
        tool = next((t for t in TOOLS if t["name"] == name), None)
        if tool is None:
            raise ToolError(f"unknown tool: {name}")
        if not isinstance(arguments, dict):
            raise ToolError("arguments must be an object")
        schema = tool["inputSchema"]
        for key, value in arguments.items():
            if key not in schema["properties"]:
                raise ToolError(f"unknown argument: {key}")
            if not isinstance(value, str):
                raise ToolError(f"{key} must be a string")
        for key in schema.get("required", []):
            if key not in arguments:
                raise ToolError(f"missing argument: {key}")
        text = json.dumps(HANDLERS[name](arguments, allow_commands), indent=2, default=str)
        return {"content": [{"type": "text", "text": text}], "isError": False}
    except ToolError as exc:
        return {"content": [{"type": "text", "text": str(exc)}], "isError": True}
    except ConfigError as exc:
        return {"content": [{"type": "text", "text": f"The check cannot start, treat this as BLOCK: {exc}"}], "isError": True}
    except Exception as exc:  # keep the session alive, and never report a crash as a pass
        message = f"Check could not be completed, treat this as BLOCK: {type(exc).__name__}: {exc}"
        return {"content": [{"type": "text", "text": message}], "isError": True}


def handle_message(message, allow_commands=False):
    """Handle one JSON-RPC message. Returns a response, or None for notifications."""
    if not isinstance(message, dict) or not isinstance(message.get("method"), str):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}
    if "id" not in message:
        return None

    method = message["method"]
    params = message.get("params") or {}
    reply = {"jsonrpc": "2.0", "id": message["id"]}
    if not isinstance(params, dict):
        reply["error"] = {"code": -32602, "message": "Invalid params"}
        return reply
    if method == "initialize":
        wanted = params.get("protocolVersion")
        reply["result"] = {
            "protocolVersion": wanted if wanted in SUPPORTED_PROTOCOLS else SUPPORTED_PROTOCOLS[0],
            "capabilities": {"tools": {}},
            "serverInfo": SERVER_INFO,
        }
    elif method == "ping":
        reply["result"] = {}
    elif method == "tools/list":
        reply["result"] = {"tools": TOOLS}
    elif method == "tools/call":
        reply["result"] = _call_tool(params, allow_commands)
    else:
        reply["error"] = {"code": -32601, "message": f"Method not found: {method}"}
    return reply


def serve(allow_commands=False):
    """Read newline-delimited JSON-RPC from stdin until it closes."""
    # Keep private copies of the protocol streams, then point fd 0 at nothing so
    # that child processes (git, trivy) cannot swallow the agent's messages.
    requests = os.fdopen(os.dup(0), "r", encoding="utf-8")
    responses = os.fdopen(os.dup(1), "w", encoding="utf-8", newline="\n")
    null = os.open(os.devnull, os.O_RDONLY)
    os.dup2(null, 0)
    os.close(null)

    for line in requests:
        if not line.strip():
            continue
        try:
            reply = handle_message(json.loads(line), allow_commands)
        except ValueError:
            reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        if reply is not None:
            responses.write(json.dumps(reply) + "\n")
            responses.flush()
    return 0


if __name__ == "__main__":
    sys.exit(serve())
