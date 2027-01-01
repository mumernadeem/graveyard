# Changes

## 0.8.1

**Wrong answer.** If no rule from an incident was found, for example because the
folder was missing, empty or in another place, 0.8.0 still said `GO` when the other
checks were fine. Now this is `BLOCK`. A project that has no incidents yet must say so
in its config:

```yaml
checks:
  incidents:
    required: false
```

Comments on the article about 0.8 led to this repair. One of them also suggested
changing every field of every rule on purpose. This is a test now.

## 0.8.0

**Wrong answers.** Until 0.7, the answer could be `GO` although a rule was broken,
could not be read, or was never checked. Examples: a mandatory scan that did not
run, a rule with a typing mistake, an image with `latest` in quotes, a manifest
without a number of replicas, skipped tests from Jest, or no information at all.
Now such a case is `BLOCK`, and every broken rule names its incident.

**What you may notice**

- `check` without any information ends with exit code 1, a wrong config with 2. Both
  were 0.
- If a rule needs `--tests`, `--k8s-dir` or `--image`, you must give it.
- `deploy_window` uses UTC, or the new field `timezone`.
- `blast_radius` needs `--base` if it is not a push or a pull request.
- A command in `custom_command` stops at the first line that fails.
- JSON: `K8s Config` is now `Kubernetes`, `Cost Impact` is `Cost Estimate`, and
  `summary` is gone.
- `learn` works only offline. Before, it sent the text to OpenAI or Google without
  asking if it found a key. It also invents fewer rules.
- PyYAML is needed.
- Removed: `min_coverage` and `compliance` (they never did anything), and the claim
  that rules would have prevented famous outages. `examples/README.md` says honestly
  which ones a check could have stopped.

**New:** `graveyard mcp` for AI agents, `timezone` for `deploy_window`, and `--base`
(in the Action and the GitLab template: `base`) for `blast_radius`.

**Repaired:** the GitLab template, the answer of the GitHub Action (`BLOCK` was empty
and `CAUTION` was `GO`), the Docker image, and two records in the same second.
