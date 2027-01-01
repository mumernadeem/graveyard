"""
The settings in .graveyard.yml.
"""
import copy
import os
import sys

import yaml

from fileio import PlainLoader, read_text, why
from rules import SEVERITIES, RuleError, percent

DEFAULTS = {
    "project": "unnamed-project",
    "environment": "production",
    "checks": {
        "incidents": {"dir": "incidents", "required": True},
        "tests": {"enabled": True, "min_pass_rate": 95},
        "security": {"enabled": True, "block_on": "CRITICAL", "warn_on": "HIGH", "max_high": 5},
        "k8s": {"enabled": True, "namespace": None, "require_limits": True, "require_probes": True,
                "min_replicas": 2, "block_latest": True},
        "dependencies": {"enabled": True, "urls": [], "warn_latency": 3},
        "cost": {"enabled": True, "warn_threshold": 50, "provider": "blended", "currency": None, "node_monthly": None,
                 "node_vcpus": None, "node_ram_gb": None, "vcpu_hour": None, "gb_ram_hour": None},
    },
}
PROVIDERS = ("aws", "gcp", "azure", "hetzner", "digitalocean", "linode", "blended", "custom")
NEVER_WORKED = {("tests", "min_coverage"): "checks.tests.min_coverage was never checked. Remove it",
                ("compliance", None): "checks.compliance never did anything. Remove it"}


class ConfigError(ValueError):
    """The config cannot be used. The text lists every problem."""


def _is_number(value, least=0, most=None):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value >= least and (most is None or value <= most)


def find_problems(config):
    """Return (errors, notes) for a config as written by a person."""
    if not isinstance(config, dict):
        return ["the file must contain settings such as 'project: my-app'"], []
    errors, notes = [], []
    errors += [f"unknown setting '{key}'" for key in config if key not in DEFAULTS]
    checks = config.get("checks", {})
    if not isinstance(checks, dict):
        return [*errors, "'checks' must contain the checks"], notes
    for name, cfg in checks.items():
        cfg = {} if cfg is None else cfg  # all settings below it are comments
        if (name, None) in NEVER_WORKED:
            notes.append(NEVER_WORKED[name, None])
            continue
        if name not in DEFAULTS["checks"] or not isinstance(cfg, dict):
            errors.append(f"checks.{name}: unknown check" if name not in DEFAULTS["checks"] else f"checks.{name} has no settings")
            continue
        for key, value in cfg.items():
            where = f"checks.{name}.{key}"
            if (name, key) in NEVER_WORKED:
                notes.append(NEVER_WORKED[name, key])
            elif (name, key) == ("incidents", "enabled"):
                errors.append(f"{where}: incident rules cannot be switched off here. Remove the rule from the incident instead")
            elif key not in DEFAULTS["checks"][name]:
                errors.append(f"unknown setting '{where}'")
            elif key in ("enabled", "required", "require_limits", "require_probes", "block_latest"):
                if not isinstance(value, bool):
                    errors.append(f"{where} must be true or false")
            elif key == "block_on" or (key == "warn_on" and value is not None):
                if str(value).upper() not in SEVERITIES:
                    errors.append(f"{where} must be one of {', '.join(SEVERITIES)}")
            elif key == "min_pass_rate":
                try:
                    percent(value if _is_number(value) else "x")
                except RuleError as e:
                    errors.append(f"{where}: {e}")
            elif key == "provider":
                if str(value).lower() not in PROVIDERS:
                    errors.append(f"{where} must be one of {', '.join(PROVIDERS)}")
            elif key == "urls":
                if not isinstance(value, list) or not all(
                        isinstance(u, str) and u.startswith("http") or
                        isinstance(u, dict) and str(u.get("url", "")).startswith("http") for u in value):
                    errors.append(f"{where} must be a list, and every entry needs a 'url' that starts with http")
            elif key in ("min_replicas", "max_high", "warn_latency", "warn_threshold", "node_monthly", "node_vcpus",
                         "node_ram_gb", "vcpu_hour", "gb_ram_hour"):
                if not _is_number(value):
                    errors.append(f"{where} must be a number")
            elif not isinstance(value, str) or not value.strip():
                errors.append(f"{where} must be a text")
    return errors, notes


def load_config(path=None):
    """
    Load the settings and fill the rest with defaults. Returns (config, was a file found).
    Raises ConfigError if the file is wrong: a gate must not run with other settings than
    the ones somebody wrote down.
    """
    config = copy.deepcopy(DEFAULTS)
    file = path or ".graveyard.yml"
    if not path and not os.path.exists(file) and os.path.exists(".graveyard.yaml"):
        raise ConfigError("rename .graveyard.yaml to .graveyard.yml, otherwise nobody reads it")
    if not os.path.exists(file):
        if path:
            raise ConfigError(f"{path} does not exist")
        return config, False
    try:
        written = yaml.load(read_text(file), Loader=PlainLoader)  # noqa: S506 - based on SafeLoader
    except (yaml.YAMLError, ValueError, OSError, RecursionError) as e:
        raise ConfigError(f"{file} cannot be read (is it YAML, saved as UTF-8?): {why(e)}") from e
    written = {} if written is None else written
    errors, notes = find_problems(written)
    if errors:
        raise ConfigError(f"{file}: " + "; ".join(errors))
    for note in notes:
        print(f"Note: {file}: {note}", file=sys.stderr)
    for key, value in written.items():
        if key != "checks":
            config[key] = str(value)
    for name, cfg in (written.get("checks") or {}).items():
        if name in config["checks"]:
            config["checks"][name].update({k: v for k, v in (cfg or {}).items() if k in DEFAULTS["checks"][name]})
    folder = ((written.get("checks") or {}).get("incidents") or {}).get("dir")
    if folder and not os.path.isdir(folder):
        raise ConfigError(f"{file}: the folder '{folder}' for incidents does not exist")
    beside = os.path.join(os.path.dirname(file), "incidents")
    if not folder and not os.path.isdir("incidents") and os.path.isdir(beside):
        raise ConfigError(f"{file}: nobody would read the incidents in {beside}. Write this folder as 'dir' below checks.incidents")
    for key in ("block_on", "warn_on"):
        if config["checks"]["security"][key]:
            config["checks"]["security"][key] = str(config["checks"]["security"][key]).upper()
    return config, True
