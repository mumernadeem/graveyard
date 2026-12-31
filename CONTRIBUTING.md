# Contributing

```bash
git clone https://github.com/mumernadeem/graveyard.git && cd graveyard
pip install -e . pytest
pytest tests/unit
```

- **Bugs:** open an issue with your files, the command and what it printed. A
  wrong `GO` is the most serious bug that Graveyard can have.
- **Changes:** open a pull request with a test. A new rule type needs a reader in
  `src/cli/rules.py`, a check in `src/cli/checks/incident_check.py`, a test for the
  broken rule, and a test for missing information. Both must block.
- **Examples:** see `examples/README.md`. Say honestly if no rule would have helped.

| File in `src/cli/` | What it does |
| --- | --- |
| `graveyard.py` | Command line and the decision |
| `rules.py` | Rule types, and reading them without guessing |
| `checks/` | One file for each check |
| `config.py` | `.graveyard.yml` |
| `ddr_writer.py` | Records |
| `mcp_server.py` | Server for AI agents |
| `incident_learner.py` | Drafts from a text |
