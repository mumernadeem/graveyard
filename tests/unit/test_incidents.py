"""Reading incident files."""
import pytest

from checks.incident_check import parse_incident_file, read_incidents
from rules import RuleError, parse_rules, read_rule


def write(tmp_path, text, name="a.md"):
    (tmp_path / name).write_text(text, encoding="utf-8")
    return str(tmp_path / name)


def test_header_and_several_blocks(tmp_path):
    found = parse_incident_file(write(tmp_path, """# Incident: Two blocks
# Date: 2025-01-01
# Severity: P1
# Service: shop

```graveyard
- type: min_pass_rate
  value: 95
```
Some text.

  ``` Graveyard
  - type: deploy_window
    block_days: friday
    block_after: 16:00
  ```
"""))
    assert (found["title"], found["date"], found["severity"], found["service"]) == ("Two blocks", "2025-01-01", "P1", "shop")
    assert found["errors"] == []
    assert found["rules"] == [{"type": "min_pass_rate", "value": 95},
                              {"type": "deploy_window", "block_days": ["friday"], "block_after": "16:00"}]


def test_the_old_form_without_a_block_still_works(tmp_path):
    found = parse_incident_file(write(tmp_path, "# Incident: Old\n\n## Deploy Rules\n\n- type: min_pass_rate\n  value: 90\n\n## Next\ntext\n"))
    assert found["rules"] == [{"type": "min_pass_rate", "value": 90}] and found["errors"] == []


def test_no_rules_is_fine(tmp_path):
    found = parse_incident_file(write(tmp_path, "# Incident: None\n\n## Deploy Rules\n\nNo rule would have helped.\n\n```graveyard\n# none\n```\n"))
    assert found["rules"] == [] and found["errors"] == []


def test_order_and_template(tmp_path):
    for name in ("b.md", "a.md", "TEMPLATE.md", "notes.txt"):
        write(tmp_path, f"# Incident: {name}\n", name)
    assert [i["file"] for i in read_incidents(str(tmp_path))] == ["a.md", "b.md"]


def test_values():
    assert read_rule({"type": "dependency", "url": "https://db.internal:5432/a:b", "name": "DB"})["url"] == "https://db.internal:5432/a:b"
    assert read_rule({"type": "env_check", "required_vars": "A, B"})["required_vars"] == ["A", "B"]
    assert read_rule({"type": "custom_command", "command": "make test"}) == {"type": "custom_command", "run": "make test"}
    assert read_rule({"type": "min_pass_rate", "value": "99.5%"})["value"] == 99.5
    assert parse_rules("- type: deploy_window\n  block_after: 16:00")[0]["block_after"] == "16:00"
    assert parse_rules("") == [] and parse_rules("# only a comment") == []


def test_a_typing_mistake_gets_a_hint():
    with pytest.raises(RuleError, match="did you mean 'deploy_window'"):
        read_rule({"type": "deploy-window", "block_days": "friday"})
