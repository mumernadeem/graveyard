"""Reading .graveyard.yml."""
import pathlib

import pytest

import config as module
from config import ConfigError, load_config

ROOT = pathlib.Path(__file__).resolve().parents[2]


def test_defaults_without_a_file():
    config, found = load_config()
    assert not found and config == module.DEFAULTS and config is not module.DEFAULTS


def test_a_file_is_merged_with_the_defaults(tmp_path):
    (tmp_path / ".graveyard.yml").write_text("project: shop # name\nchecks:\n  tests:\n    min_pass_rate: 80  # low\n", encoding="utf-8")
    config, found = load_config()
    assert found and config["project"] == "shop"
    assert config["checks"]["tests"] == {"enabled": True, "min_pass_rate": 80}
    assert config["checks"]["k8s"]["min_replicas"] == 2


def test_the_example_has_the_real_defaults():
    config, _ = load_config(str(ROOT / ".graveyard.example.yml"))
    assert {**config, "project": "unnamed-project"} == module.DEFAULTS
    text = (ROOT / ".graveyard.example.yml").read_text(encoding="utf-8")
    missing = [f"{name}.{key}" for name, cfg in module.DEFAULTS["checks"].items() for key in cfg if f"{key}:" not in text]
    assert missing == []


def test_settings_that_never_worked_are_named(tmp_path, capsys):
    (tmp_path / ".graveyard.yml").write_text("checks: {tests: {min_coverage: 80}, compliance: {enabled: true}}", encoding="utf-8")
    load_config()
    assert "min_coverage was never checked" in capsys.readouterr().err


def test_changing_a_config_does_not_change_the_defaults(tmp_path):
    config, _ = load_config()
    config["checks"]["dependencies"]["urls"].append("http://x")
    assert module.DEFAULTS["checks"]["dependencies"]["urls"] == []


def test_all_mistakes_are_named_together(tmp_path):
    (tmp_path / "c.yml").write_text("checks: {tests: {min_pass_rate: 200}, k8s: {min_replicas: -1}}", encoding="utf-8")
    with pytest.raises(ConfigError, match="min_pass_rate.*min_replicas"):
        load_config("c.yml")
