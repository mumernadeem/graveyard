"""Files that were saved on Windows in another encoding than UTF-8."""
import pytest

from checks.incident_check import check_rule, read_incidents
from config import ConfigError, load_config
from fileio import read_text

RULE = {"type": "env_check", "required_vars": ["GRAVEYARD_LEGACY_VAR"]}
UNDECODABLE = b"project: caf\xe9 \x81\x8d\n"  # not UTF-8, and not defined in CP1252


def test_utf8_with_a_mark_at_the_start(tmp_path):
    (tmp_path / "a.md").write_bytes(b"\xef\xbb\xbf# Caf\xc3\xa9\r\nline2\r\n")
    assert read_text(str(tmp_path / "a.md")) == "# Café\nline2\n"


def test_an_old_windows_incident_is_read(tmp_path):
    (tmp_path / "cafe.md").write_bytes("# Incident: Café outage\n\n```graveyard\n- type: min_replicas\n  value: 4\n```\n".encode("cp1252"))
    found = read_incidents(str(tmp_path))
    assert found[0]["title"] == "Café outage" and found[0]["rules"] == [{"type": "min_replicas", "value": 4}]


def test_an_old_windows_config_is_read(tmp_path):
    (tmp_path / ".graveyard.yml").write_bytes("# Café\nproject: cafe\n".encode("cp1252"))
    assert load_config()[0]["project"] == "cafe"


def test_files_that_nobody_can_read_are_errors(tmp_path):
    (tmp_path / ".graveyard.yml").write_bytes(UNDECODABLE)
    with pytest.raises(ConfigError, match="UTF-8"):
        load_config()
    (tmp_path / "x.md").write_bytes(UNDECODABLE)
    assert "cannot be read" in read_incidents(str(tmp_path))[0]["errors"][0]
    (tmp_path / ".env").write_bytes(b"GRAVEYARD_LEGACY_VAR=\x81\x8d\n")
    status, reason = check_rule(RULE, {})
    assert status == "FAIL" and "UTF-8" in reason


def test_an_old_windows_env_file_is_read(tmp_path):
    (tmp_path / ".env").write_bytes("# café\nGRAVEYARD_LEGACY_VAR=é1\n".encode("cp1252"))
    assert check_rule(RULE, {})[0] == "PASS"
