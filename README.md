# Graveyard

[![Tests](https://github.com/mumernadeem/graveyard/actions/workflows/tests.yml/badge.svg)](https://github.com/mumernadeem/graveyard/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

**Write a rule into the report of an incident. Graveyard checks it before every
deploy, and tells you which incident it comes from.**

[Try it in your browser](https://graveyard-gate.duckdns.org), without an installation.

```bash
pip install git+https://github.com/mumernadeem/graveyard.git
graveyard demo
```

If pip says `externally-managed-environment`, use `pipx install` instead of
`pip install`.

```text
  ❌ Incident Gates 3 incidents, 3 rules: 1 passed, 2 broken
       ❌ At least 2 replicas (Deployment checkout has 1)
          because of: Checkout was down during server maintenance [P1]
       ❌ No image with the tag latest or without a tag (Deployment checkout uses shop/checkout:latest (tag latest))
          because of: The rollback brought back the broken version [P2]
       ✅ At least 100% of the tests pass (142/142 passed, 100%)
          because of: A hotfix went out with a failing test [P2]

  BLOCK: failed: Incident Gates, Kubernetes
```

The demo needs no setup, uses no network and writes nothing into your folder.

## Why

After an incident, somebody writes "we should have checked X". Then the report is
forgotten. In Graveyard, the report itself contains the check. When it blocks a
deploy a year later, everybody can read why it is there.

## An incident

A Markdown file in the folder `incidents/`:

````markdown
# Incident: Checkout was down during server maintenance
# Date: 2025-03-15
# Severity: P1

The only copy of checkout ran on a server that was restarted.

```graveyard
- type: min_replicas
  value: 2
```
````

```bash
graveyard init                 # create a config and an incident template
graveyard validate             # find mistakes in your files
graveyard check --k8s-dir k8s/ --tests results/
```

| Answer | Meaning | Exit code |
| --- | --- | --- |
| `GO` | Something was checked, and nothing is broken. It also names what was not checked | 0 |
| `CAUTION` | A person should look, for example at vulnerabilities below your limit | 0 |
| `BLOCK` | A rule or a check is broken, or could not be proven | 1 |
| no answer | The check could not start, for example because of a mistake in the config | 2 |

## No proof, no GO

A gate that says yes without looking is worse than no gate. So:

- If nothing was checked, the answer is `BLOCK`.
- If no rule from an incident is found, for example because the folder is wrong,
  the answer is `BLOCK`. If your project has no incidents yet, write
  `required: false` below `checks.incidents` in the config.
- If a rule needs test results, manifests or a scan and you did not give them,
  the answer is `BLOCK`. The only exception is a `security_scan` rule with
  `required: false`.
- If a rule has a typing mistake, or stands outside of a block, the answer is
  `BLOCK`.
- A rule from an incident can make the gate stricter, never weaker.

Until version 0.7, most of these cases said `GO`, and until 0.8.0 the case
without any rule. If you used it, please read
the [changes](CHANGELOG.md) and update. A wrong `GO` is the worst bug that this
tool can have, so please report every one.

## The rules

| Type | Fields | Needs |
| --- | --- | --- |
| `min_replicas` | `value` | `--k8s-dir` |
| `image_tag` | `block_latest: true` | `--k8s-dir`, or `--image` (this also starts a scan) |
| `min_pass_rate` | `value` in percent, skipped tests do not count | `--tests` (JUnit XML) |
| `security_scan` | `block_on` (this severity and above), `max_high`, `required` (default true) | `--image` and [Trivy](https://trivy.dev) |
| `deploy_window` | `block_days`, `block_after: 16:00`, `timezone` (default UTC) | |
| `dependency` | `url`, `name`, `timeout` | network |
| `env_check` | `required_vars: A, B` | the variables of the job that runs Graveyard and a file `.env` there, not those of your application |
| `blast_radius` | `max_lines`, `max_files`, `block_days` | Git with the full history, and `--base` |
| `custom_command` | `run`, `name`, `timeout` | it stops at the first line that fails, as `sh -e` does |

`custom_command` is often the best rule: write a small test for exactly the
thing that broke, and run it. `examples/` shows what such checks could and could
not have stopped in [six famous outages](examples/README.md).

`blast_radius` compares all commits of a pull request, or one push. For everything
else, give the last deployed commit with `--base`.

Incidents are all `.md` and `.markdown` files in the folder and below it. Only
`README.md` and `TEMPLATE.md` directly in the folder do not count.

Rendered manifests are needed for Helm and Kustomize:

```bash
kubectl kustomize deploy/ > rendered.yaml && graveyard check --k8s-dir rendered.yaml
helm template my-app ./chart > rendered.yaml && graveyard check --k8s-dir rendered.yaml
```

Graveyard knows Deployment, StatefulSet, ReplicaSet, ReplicationController,
DaemonSet, Job, CronJob, Pod and the Rollout of Argo. If another kind also starts
containers, it is named, and the rules about manifests are not proven. Pods that
belong to a Deployment, and the tests of a Helm chart, are left out.

Besides your rules, Graveyard checks a few basics such as replicas, limits and
probes. [`.graveyard.example.yml`](.graveyard.example.yml) lists every setting.

## In an emergency

There is no switch that ignores the rules. Remove the one rule in a commit that
somebody reviews, or deploy without Graveyard and write down why. Put the rule
back afterwards.

## In a pipeline

GitHub Actions:

```yaml
- uses: actions/checkout@v7
  with:
    fetch-depth: 0   # only needed for blast_radius
- id: gate
  uses: mumernadeem/graveyard@master   # better: a commit
  with:
    tests: results/
    k8s-dir: k8s/
```

The step fails on `BLOCK`. `steps.gate.outputs.decision` has the answer.

GitLab CI: see [`gitlab-ci-template.yml`](gitlab-ci-template.yml).

Docker, with Trivy inside:

```bash
docker build -t graveyard .
docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp -v "$PWD:/project" graveyard check --k8s-dir k8s/
```

## For AI agents

```bash
claude mcp add graveyard -- graveyard mcp
```

An agent can then list the rules, check a deploy and draft an incident file. It
cannot run `custom_command` rules unless you start the server with
`--allow-commands`. This helps an agent, but it does not stop one that ignores
the tool. Keep the check in your pipeline.

## Is this the right tool for you?

Probably not, if you want

- rules that also hold when somebody goes around your pipeline: use [ValidatingAdmissionPolicy](https://kubernetes.io/docs/reference/access-authn-authz/validating-admission-policy/)
  or [Kyverno](https://kyverno.io) in the cluster. Graveyard runs only where you
  call it, and somebody who can change the repository can change a rule.
- only deploy windows: [Argo CD](https://argo-cd.readthedocs.io/en/stable/user-guide/sync_windows/) has them.
- hundreds of best practices: use [Checkov](https://www.checkov.io) or
  [Trivy](https://trivy.dev).

Graveyard is for small teams that want to keep the reason together with the
rule. It works beside these tools.

## Good to know

- Every check writes a record into `deploy-records/`. These are normal files that
  can be changed. For an audit, keep them as CI artifacts. They contain the name of
  the person, the commit, every result, and the first line that a failed
  `custom_command` printed. Everybody who can read a repository can download its
  artifacts, so a command must not print secrets.
- `custom_command` runs commands from your repository. Treat a pull request that
  changes `incidents/` like one that changes code, and do not run the check with
  secrets for pull requests from strangers.
- `graveyard learn report.txt` drafts an incident file. It only looks for clear
  words, works offline, and needs a person to finish it.
- Python 3.9 or newer. pip also installs PyYAML and tzdata.

## License

MIT, see [LICENSE](LICENSE). Contributions are welcome: [CONTRIBUTING.md](CONTRIBUTING.md).
