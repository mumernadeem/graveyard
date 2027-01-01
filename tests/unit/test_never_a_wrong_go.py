"""
The most important tests: the gate must not say GO if a rule is broken, cannot be
read, or was not checked.
"""
import datetime
import json
import subprocess

import pytest

from checks import dependency_check, security_check
from checks.incident_check import check_rule
from rules import read_rule

THURSDAY = datetime.datetime(2026, 12, 31, 17, 30, tzinfo=datetime.timezone.utc)
FRIDAY = THURSDAY + datetime.timedelta(days=1)


# ─── Nothing was checked ─────────────────────────────────────────────────

def test_empty_folder_is_not_a_go(check):
    code, decision, text = check()
    assert (code, decision) == (1, "BLOCK") and "nothing was checked" in text


def test_a_cost_estimate_is_not_a_check(check, manifest, tmp_path):
    (tmp_path / ".graveyard.yml").write_text("checks: {k8s: {enabled: false}}", encoding="utf-8")
    assert check("--k8s-dir", manifest())[1] == "BLOCK"


@pytest.mark.parametrize("rule", [
    "- type: security_scan\n  required: true",
    "- type: security_scan\n  block_on: CRITICAL",
    "- type: min_pass_rate\n  value: 99",
])
def test_rule_without_its_information_blocks(check, incident, manifest, rule):
    incident(rule)
    code, decision, text = check("--k8s-dir", manifest())
    assert (code, decision) == (1, "BLOCK") and "not proven" in text and "Story one" in text


@pytest.mark.parametrize("rule", ["- type: min_replicas\n  value: 2", "- type: image_tag\n  block_latest: true"])
def test_manifest_rule_without_manifests_blocks(check, incident, tests_xml, rule):
    incident(rule)
    assert check("--tests", tests_xml(10))[1] == "BLOCK"


def test_an_incident_switches_a_check_on_again(check, incident, tests_xml, tmp_path):
    (tmp_path / ".graveyard.yml").write_text("checks: {tests: {enabled: false}}", encoding="utf-8")
    incident("- type: min_pass_rate\n  value: 100")
    assert check("--tests", tests_xml(10, failures=1))[1] == "BLOCK"
    assert check("--tests", tests_xml(10))[1] == "GO"


# ─── A rule with a mistake ───────────────────────────────────────────────

@pytest.mark.parametrize("rule", [
    "- type: deploy-window\n  block_days: friday",
    "- type: deploy_window\n  block_day: friday",
    "- type: deploy_window\n  block_days: fridays",
    "- type: deploy_window\n  block_days: friday\n  block_after: 4pm",
    "- type: deploy_window\n  block_days: friday\n  timezone: Mars/Base",
    "- type: deploy_window",
    "- type: min_replicas\n  value: many",
    "- type: min_replicas\n  value: 3\n  value: 1",
    "- type: min_pass_rate\n  value: 101",
    "- type: min_pass_rate\n  value: 0.95",
    "- type: min_replicas\n  value: inf",
    "- type: image_tag\n  block_latest: false",
    "- type: env_check\n  required_vars:\n    - PATH\n    - API_KEY: the key for x",
    "- type: deploy_window\n  block_days:\n    - monday\n    - thursday: all day",
    "- type: security_scan\n  block_on: SEVERE",
    "- type: blast_radius\n  block_days: friday",
    "- type: dependency\n  url: example.com",
    "- min_replicas: 3",
    "type: min_replicas\nvalue: 3",
    "- type: min_replicas\n value: 3\n   more: [",
])
def test_a_rule_with_a_mistake_blocks(check, incident, tests_xml, rule):
    incident(rule)
    code, decision, text = check("--tests", tests_xml(10))
    assert (code, decision) == (1, "BLOCK") and "cannot be enforced" in text


RULE_TEXT = "- type: min_replicas\n  value: 3\n"


@pytest.mark.parametrize("text", [
    f"```graveyard\n{RULE_TEXT}", f"~~~graveyard\n{RULE_TEXT}~~~", f"````graveyard\n{RULE_TEXT}````", f"```yaml\n{RULE_TEXT}```",
    f"```yaml graveyard\n{RULE_TEXT}```", f"```graveyrd\n{RULE_TEXT}```", f"### Deploy Rules\n\n{RULE_TEXT}",
    "> ```graveyard\n> - type: min_replicas\n>   value: 3\n> ```", f"```graveyard\n{RULE_TEXT}```\n~~~graveyard\n{RULE_TEXT}~~~",
    f"## Deploy Rules\n\n- type: image_tag\n  block_latest: true\n# more copies\n{RULE_TEXT}",
    f"## Deploy Rules\n\n{RULE_TEXT}\n## New\n\n```graveyard\n{RULE_TEXT}```",
])
def test_a_rule_outside_of_a_good_block_blocks(check, manifest, tmp_path, text):
    (tmp_path / "incidents").mkdir()
    (tmp_path / "incidents/x.md").write_text(f"# Incident: X\n\n{text}\n", encoding="utf-8")
    code, decision, printed = check("--k8s-dir", manifest())
    assert decision == "BLOCK" and "outside of a block" in printed


def test_other_text_with_type_is_no_mistake(check, incident, manifest, tmp_path):
    incident("- type: min_replicas\n  value: 2")
    (tmp_path / "incidents/x.md").write_text("# Incident: X\n\n```yaml\n- type: Ready\n```\nThe graveyard shift was on call.\n", encoding="utf-8")
    assert check("--k8s-dir", manifest())[1] == "GO"


@pytest.mark.parametrize("name,encoding", [("a.markdown", "utf-8"), ("A.MD", "utf-8"), ("2025-db/README.md", "utf-8"), ("a.md", "utf-16")])
def test_no_incident_is_overlooked(check, manifest, tmp_path, name, encoding):
    path = tmp_path / "incidents" / name
    path.parent.mkdir(parents=True)
    path.write_text("# Incident: X\n\n```graveyard\n- type: min_replicas\n  value: 5\n```\n", encoding=encoding)
    assert check("--k8s-dir", manifest())[1] == "BLOCK"


@pytest.mark.parametrize("days", ["thursday, friday", "[thursday, friday]", "\n    - thursday\n    - friday", "THU",
                                  "thursday,   # freeze"])
@pytest.mark.parametrize("name", ["type: deploy_window", 'type: "deploy_window"'])
def test_every_way_to_write_days_works(incident, days, name):
    from checks.incident_check import parse_incident_file
    found = parse_incident_file(incident(f"- {name}\n  block_days: {days}"))
    assert found["errors"] == []
    assert check_rule(found["rules"][0], {}, THURSDAY)[0] == "FAIL"


def test_the_type_does_not_have_to_be_first(incident):
    from checks.incident_check import parse_incident_file
    assert parse_incident_file(incident("- value: 3\n  type: min_replicas"))["rules"] == [{"type": "min_replicas", "value": 3}]


def test_a_check_that_is_switched_off_gives_only_facts(check, incident, manifest, tmp_path):
    (tmp_path / ".graveyard.yml").write_text("checks: {k8s: {enabled: false}, security: {enabled: false}}", encoding="utf-8")
    incident("- type: image_tag\n  block_latest: true")
    no_limits = ("          resources: {limits: {memory: 128Mi}}\n", "")
    assert check("--k8s-dir", manifest(no_limits))[1] == "GO"
    latest = manifest(no_limits, ("web:1.2.3", "web:latest"))
    assert check("--k8s-dir", latest, "--image", "shop/web:1.0")[1] == "BLOCK"


# ─── Two incidents ───────────────────────────────────────────────────────

def test_a_weaker_incident_cannot_weaken_a_stronger_one(check, incident, tests_xml):
    incident("- type: min_pass_rate\n  value: 100", "a")
    incident("- type: min_pass_rate\n  value: 10", "b")
    code, decision, text = check("--tests", tests_xml(100, failures=1))
    assert decision == "BLOCK" and "1 passed, 1 broken" in text


def test_an_incident_cannot_weaken_the_config(check, incident, tests_xml):
    incident("- type: min_pass_rate\n  value: 10")
    assert check("--tests", tests_xml(100, failures=50))[1] == "BLOCK"


# ─── Time ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("rule,now,expected", [
    ({"block_days": "friday"}, FRIDAY, "FAIL"),
    ({"block_days": "friday"}, THURSDAY, "PASS"),
    ({"block_days": "friday,"}, THURSDAY, "PASS"),
    ({"block_days": "friday", "block_after": "17:30"}, FRIDAY, "FAIL"),
    ({"block_days": "friday", "block_after": "17:31"}, FRIDAY, "PASS"),
    ({"block_days": "friday", "block_after": "9:00"}, FRIDAY, "FAIL"),
    ({"block_days": "weekend"}, FRIDAY + datetime.timedelta(days=2), "FAIL"),
])
def test_deploy_window(rule, now, expected):
    assert check_rule(read_rule({"type": "deploy_window", **rule}), {}, now)[0] == expected


def test_deploy_window_in_another_time_zone():
    try:
        rule = read_rule({"type": "deploy_window", "block_days": "friday", "timezone": "Asia/Karachi"})
    except ValueError:
        pytest.skip("this Python has no time zones (pip install tzdata)")
    assert check_rule(rule, {}, THURSDAY)[0] == "PASS"
    assert check_rule(rule, {}, THURSDAY + datetime.timedelta(hours=2))[0] == "FAIL"  # 00:30 on Friday there


# ─── Kubernetes ──────────────────────────────────────────────────────────

SECOND = "\n---\napiVersion: apps/v1\nkind: Deployment\nmetadata: {name: two}\nspec:\n  replicas: 1\n  template: {spec: {containers: [{name: a, image: 'a:1'}]}}\n"


@pytest.mark.parametrize("changes,extra,reason", [
    ([("shop/web:1.2.3", '"shop/web:latest"')], "", "latest"),
    ([("shop/web:1.2.3", "registry.local:5000/web")], "", "no tag"),
    ([("  replicas: 3\n", "")], "", "has 1"),
    ([("  replicas: 3\n", "  replicas: 0\n")], "", "has 0"),
    ([], SECOND, "Deployment two has 1"),
    ([("kind: Deployment", "kind: StatefulSet"), ("replicas: 3", "replicas: 1")], "", "StatefulSet web has 1"),
    ([("livenessProbe:", "# livenessProbe:")], "", "no livenessProbe"),
    ([("          resources: {limits: {memory: 128Mi}}\n", "          # limits: yes\n")], "", "no resource limits"),
    ([], "        - {name: side, image: 'side:1'}\n", "container side: no resource limits"),
    ([], "      initContainers: [{name: i, image: tool}]\n", "uses tool"),
    ([("replicas: 3", "replicas: {{ .Values.replicas }}")], "", "helm template"),
    ([("containers:", "container:")], "", "not complete"),
    ([("replicas: 3", "replicas:")], "", "has 1"),
    ([("replicas: 3", "replicas: '3'")], "", "has 3"),
    ([("shop/web:1.2.3", "shop/web:${TAG}")], "", "not filled in"),
    ([("shop/web:1.2.3", "'shop/web:'")], "", "not filled in"),
    ([], "---\nkind: HorizontalPodAutoscaler\nmetadata: {namespace: prod}\nspec: {minReplicas: 1, scaleTargetRef: {kind: Deployment, name: web}}\n", "has 1"),
    ([], "---\nkind: ScaledObject\nspec: {scaleTargetRef: {name: web}}\n", "has 0"),
    ([("{limits: {memory: 128Mi}}", "small")], "", "not complete"),
    ([("  replicas: 3\n", "  replicas: 3\n  replicas: 1\n")], "", "twice"),
    ([("kind: Deployment", "kind: Rollout"), ("replicas: 3", "replicas: 1")], "", "Rollout web has 1"),
    ([], "---\n- a list\n", "not a Kubernetes object"),
    ([("  replicas: 3\n", "  replicas: 1\n")], "---\nkind: HorizontalPodAutoscaler\nmetadata: {namespace: other}\nspec: {minReplicas: 3, scaleTargetRef: {kind: Deployment, name: web}}\n", "has 1"),
    ([], "---\nkind: HorizontalPodAutoscaler\nspec: {minReplicas: , scaleTargetRef: {kind: Deployment, name: web}}\n", "has 1"),
])
def test_a_bad_manifest_blocks(check, manifest, changes, extra, reason):
    code, decision, text = check("--k8s-dir", manifest(*changes, extra=extra))
    assert (code, decision) == (1, "BLOCK") and reason in text


@pytest.mark.parametrize("changes,extra", [
    ([], ""),
    ([("shop/web:1.2.3", "registry.local:5000/web:2")], ""),
    ([("shop/web:1.2.3", "shop/web@sha256:" + "a" * 64)], ""),
    ([("limits: {memory: 128Mi}", "limits: {cpu: 100m}, requests: {cpu: odd}")], ""),
    ([("  replicas: 3\n", "")], "---\nkind: HorizontalPodAutoscaler\nspec: {minReplicas: 3, scaleTargetRef: {kind: Deployment, name: web}}\n"),
    ([], "---\nkind: ConfigMap\ndata: {a: 'image: x:latest', day: 2025-02-30}\n---\n"),
    ([], "---\nkind: CustomResourceDefinition\nspec: {enum: [\n =, '!=']}\n"),
    ([], "---\nkind: Pod\nmetadata: {name: t, annotations: {helm.sh/hook: test}}\nspec: {containers: [{image: busybox}]}\n"),
    ([], "---\nkind: Pod\nmetadata: {name: p, ownerReferences: [{kind: ReplicaSet, controller: true}]}\nspec: {containers: [{image: a}]}\n"),
    ([], "---\nkind: ReplicaSet\nmetadata: {name: old, ownerReferences: [{controller: true}]}\nspec: {replicas: 0, template: {spec: {containers: [{image: a}]}}}\n"),
    ([("  replicas: 3\n", "")], "---\nkind: ScaledObject\nspec: {minReplicaCount: 3, scaleTargetRef: {name: web}}\n"),
    ([("  name: web\nspec", "  name: web\n  labels: &l {a: b}\n  annotations: {<<: *l, c: d}\nspec")], ""),
])
def test_a_good_manifest_passes(check, manifest, changes, extra):
    assert check("--k8s-dir", manifest(*changes, extra=extra))[:2] == (0, "GO")


def test_a_list_from_kubectl_is_read(check, tmp_path, manifest):
    import yaml
    with open(manifest(("replicas: 3", "replicas: 1")), encoding="utf-8") as f:
        items = [yaml.safe_load(f)]
    (tmp_path / "live.yaml").write_text(yaml.safe_dump({"kind": "List", "items": items}), encoding="utf-8")
    assert check("--k8s-dir", "live.yaml")[1] == "BLOCK"


@pytest.mark.parametrize("rule", ["- type: min_replicas\n  value: 3", "- type: image_tag\n  block_latest: true"])
@pytest.mark.parametrize("kind,spec", [
    ("Service", "{template: {spec: {containers: [{image: x}]}}}"),  # Knative
    ("ScaledJob", "{jobTargetRef: {template: {spec: {containers: [{image: x}]}}}}"),  # KEDA
    ("Workflow", "{templates: [{container: {image: x}}]}"),  # Argo
])
def test_an_unknown_kind_beside_a_good_deployment_blocks_a_rule(check, incident, manifest, rule, kind, spec):
    path = manifest(extra=f"---\nkind: {kind}\nmetadata: {{name: k}}\nspec: {spec}\n")
    code, decision, text = check("--k8s-dir", path)
    assert decision == "GO" and f"unknown kind: {kind} k" in text
    incident(rule)
    assert check("--k8s-dir", path)[1] == "BLOCK"


def test_a_folder_that_must_be_rendered_blocks(check, manifest, tmp_path):
    folder = tmp_path / "k8s"
    folder.mkdir()
    (folder / "app.yaml").write_text(open(manifest(), encoding="utf-8").read(), encoding="utf-8")
    assert check("--k8s-dir", "k8s")[1] == "GO"
    (folder / "b.json").write_text('{"kind": "Deployment", "metadata": {"name": "j"}, "spec": {"template": {"spec": {"containers": [{"image": "a:latest"}]}}}}', encoding="utf-8")
    assert "Deployment j has 1" in check("--k8s-dir", "k8s")[2]
    (folder / "b.json").unlink()
    (folder / "kustomization.yaml").write_text("images: [{name: shop/web, newTag: latest}]", encoding="utf-8")
    assert check("--k8s-dir", "k8s")[1] == "BLOCK"


@pytest.mark.parametrize("kind", ["Pod", "DaemonSet"])
def test_min_replicas_needs_a_number(check, incident, tmp_path, kind):
    incident("- type: min_replicas\n  value: 3")
    pod = "{containers: [{name: a, image: 'a:1'}]}"
    (tmp_path / "a.yaml").write_text(f"kind: {kind}\nmetadata: {{name: a}}\nspec: {pod if kind == 'Pod' else '{template: {spec: ' + pod + '}}'}\n", encoding="utf-8")
    text = check("--k8s-dir", "a.yaml")[2]
    assert "❌ At least 3 replicas" in text


def test_namespace(check, manifest):
    path = manifest()
    assert check("--k8s-dir", path, "--namespace", "shop")[1] == "GO"  # Helm or Argo CD adds the namespace later
    path = manifest(("  name: web\nspec", "  name: web\n  namespace: test\nspec"))
    assert check("--k8s-dir", path)[1] == "GO"
    assert check("--k8s-dir", path, "--namespace", "shop")[1] == "BLOCK"


def test_wrong_paths_block(check, tests_xml, manifest):
    assert check("--tests", tests_xml(10), "--k8s-dir", "missing")[1] == "BLOCK"
    assert check("--k8s-dir", manifest(), "--tests", "missing")[1] == "BLOCK"


# ─── Tests ───────────────────────────────────────────────────────────────

def test_the_pass_rate_is_not_rounded(check, incident, tests_xml):
    incident("- type: min_pass_rate\n  value: 100")
    code, decision, text = check("--tests", tests_xml(2500, failures=1))
    assert decision == "BLOCK" and "99.9%" in text and "(100%" not in text


@pytest.mark.parametrize("text,passed", [
    # Jest, Vitest and Go forget skipped tests on the outer element, Node.js writes no totals at all.
    ('<testsuites tests="4" failures="0"><testsuite tests="4" skipped="3"/></testsuites>', "1/1 passed"),
    ('<testsuites><testcase><failure/></testcase><testsuite tests="2"><testcase/><testcase/></testsuite></testsuites>', "2/3 passed"),
    ('<testsuites tests="5"><testsuite tests="5" failures="5"/></testsuites>', "0/5 passed"),
    ('<testsuites><testsuite name="a"><testsuite tests="5" failures="1"/></testsuite></testsuites>', "4/5 passed"),
    ('<testsuite tests="3" errors="1"><testcase/><testcase><error/></testcase><testcase><skipped/></testcase></testsuite>', "1/2 passed"),
])
def test_the_files_of_different_tools(check, tmp_path, text, passed):
    (tmp_path / "r.xml").write_text(text, encoding="utf-8")
    assert passed in check("--tests", "r.xml")[2]


def test_a_coverage_report_beside_the_results_is_named(check, tests_xml, tmp_path):
    (tmp_path / "r").mkdir()
    (tmp_path / "r/coverage.xml").write_text("<coverage/>", encoding="utf-8")
    assert check("--tests", "r")[1] == "BLOCK"
    tests_xml(3, name="r/junit.xml")
    code, decision, text = check("--tests", "r")
    assert decision == "GO" and "Not a test result: coverage.xml" in text


@pytest.mark.parametrize("bad", ["<testsuite", "<html/>", '<testsuite tests="x"/>', '<testsuite tests="1" failures="2"/>', "<testsuites/>"])
def test_one_bad_file_beside_a_good_one_blocks(check, tmp_path, bad):
    (tmp_path / "r").mkdir()
    (tmp_path / "r/good.xml").write_text('<testsuite tests="5"/>', encoding="utf-8")
    (tmp_path / "r/bad.xml").write_text(bad, encoding="utf-8")
    expected = "GO" if bad == "<testsuites/>" else "BLOCK"  # an empty report is a report
    assert check("--tests", "r")[1] == expected


def test_only_skipped_tests_block(check, tests_xml):
    assert check("--tests", tests_xml(5, skipped=5))[1] == "BLOCK"


# ─── Security ────────────────────────────────────────────────────────────

@pytest.fixture
def trivy(monkeypatch):
    """Pretend that Trivy found this."""
    def answer(*severities, code=0, text=None, **more):
        found = {"Results": [{"Vulnerabilities": None}, {"Vulnerabilities": [{"Severity": s} for s in severities]}], **more}
        monkeypatch.setattr(security_check.shutil, "which", lambda _: "trivy")
        monkeypatch.setattr(security_check.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(
            a, code, json.dumps(found) if text is None else text, "it broke"))
    return answer


@pytest.mark.parametrize("block_on,found,expected", [
    ("CRITICAL", ["CRITICAL"], "BLOCK"), ("critical", ["CRITICAL"], "BLOCK"), ("HIGH", ["CRITICAL"], "BLOCK"),
    ("MEDIUM", ["HIGH"], "BLOCK"), ("LOW", ["LOW"], "BLOCK"), ("CRITICAL", ["HIGH"], "CAUTION"), ("CRITICAL", ["LOW"], "GO"),
    ("CRITICAL", ["HIGH"] * 6, "BLOCK"), ("CRITICAL", ["critical"], "BLOCK"), ("LOW", ["UNKNOWN"], "BLOCK"), ("CRITICAL", ["new"], "CAUTION"),
])
def test_severity(check, trivy, tmp_path, block_on, found, expected):
    trivy(*found)
    (tmp_path / ".graveyard.yml").write_text(f"checks: {{security: {{block_on: {block_on}}}}}", encoding="utf-8")
    assert check("--image", "a:1")[1] == expected


def test_a_scan_that_did_not_work_blocks(check, trivy, monkeypatch):
    trivy(code=1)
    assert check("--image", "a:1")[1] == "BLOCK"
    trivy(text="not json")
    assert check("--image", "a:1")[1] == "BLOCK"
    trivy(Results=None)
    assert check("--image", "a:1")[1] == "BLOCK"
    trivy(Metadata={"OS": {"EOSL": True}})
    assert check("--image", "a:1")[1] == "BLOCK"
    monkeypatch.setattr(security_check.shutil, "which", lambda _: None)
    assert check("--image", "a:1")[1] == "BLOCK"


def test_scan_rule_with_a_scan(check, incident, trivy):
    incident("- type: security_scan\n  max_high: 0")
    trivy("HIGH")
    assert check("--image", "a:1")[1] == "BLOCK"
    trivy()
    assert check("--image", "a:1")[1] == "GO"


# ─── Size of the change ──────────────────────────────────────────────────

def git(*args, cwd="."):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.test", "-c", "protocol.file.allow=always", *args],
                   cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    folder = tmp_path / "repo"
    folder.mkdir()
    git("init", "-q", "-b", "main", cwd=folder)
    for number, lines in enumerate((1, 900, 5)):
        (folder / f"{number}.txt").write_text("line\n" * lines, encoding="utf-8")
        git("add", ".", cwd=folder)
        git("commit", "-qm", str(number), cwd=folder)
    return folder


RULE = {"type": "blast_radius", "max_lines": 500}


def test_size_of_the_last_commit_and_of_a_whole_push(repo, monkeypatch, tmp_path):
    monkeypatch.chdir(repo)
    assert "not proven" in check_rule(RULE, {})[1]  # nobody said what was deployed last
    assert check_rule(RULE, {"base": "HEAD~1"})[0] == "PASS"
    assert check_rule(RULE, {"base": "HEAD~2"})[0] == "FAIL"
    assert "nothing is new" in check_rule(RULE, {"base": "main"})[1]
    git("checkout", "-q", "-b", "hotfix", "HEAD~2")  # without the 900 lines that are deployed
    (repo / "0.txt").write_text("fix\n", encoding="utf-8")
    git("commit", "-qam", "fix")
    assert check_rule(RULE, {"base": "main"})[0] == "FAIL"
    git("checkout", "-q", "main")
    monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_dispatch")
    assert check_rule(RULE, {})[0] == "FAIL"
    (repo / ".gitattributes").write_text("*.txt -diff\n", encoding="utf-8")
    assert "900 lines" in check_rule({**RULE, "max_lines": 1}, {"base": "HEAD~2"})[1].replace("905", "900")
    first = subprocess.run(["git", "rev-parse", "HEAD~2"], capture_output=True, text=True).stdout.strip()
    monkeypatch.setenv("GITHUB_EVENT_NAME", "push")
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(tmp_path / "event.json"))
    (tmp_path / "event.json").write_text(json.dumps({"before": first}), encoding="utf-8")
    assert check_rule(RULE, {})[0] == "FAIL"
    (tmp_path / "event.json").write_text(json.dumps({"before": "0" * 40}), encoding="utf-8")
    assert "not proven" in check_rule(RULE, {})[1]


def test_size_without_the_history_blocks(repo, tmp_path, monkeypatch):
    git("clone", "-q", "--depth=1", repo.as_uri(), str(tmp_path / "shallow"))
    monkeypatch.chdir(tmp_path / "shallow")
    status, reason = check_rule(RULE, {"base": "HEAD~1"})
    assert status == "FAIL" and "fetch-depth" in reason
    monkeypatch.chdir(tmp_path)  # no repository at all
    assert check_rule(RULE, {})[0] == "FAIL"


# ─── The other rules ─────────────────────────────────────────────────────

@pytest.mark.parametrize("line,expected", [("", "FAIL"), ("A_KEY=", "FAIL"), ('A_KEY=""', "FAIL"), ("#A_KEY=1", "FAIL"),
                                           ("A_KEY=1", "PASS"), ("export A_KEY='1'", "PASS"),
                                           ("A_KEY=   # fill this in", "FAIL"), ("A_KEY='  '", "FAIL"), ("A_KEY=#1", "FAIL"),
                                           ("A_KEY=a#b", "PASS"), ('A_KEY="# x" # y', "PASS")])
def test_environment_variables(tmp_path, monkeypatch, line, expected):
    monkeypatch.delenv("A_KEY", raising=False)
    (tmp_path / ".env").write_text(line + "\n", encoding="utf-8")
    assert check_rule(read_rule({"type": "env_check", "required_vars": "A_KEY"}), {})[0] == expected


def test_commands():
    assert check_rule({"type": "custom_command", "run": "exit 0"}, {})[0] == "PASS"
    assert check_rule({"type": "custom_command", "run": "exit 3"}, {})[0] == "FAIL"
    assert check_rule({"type": "custom_command", "run": "exit 0"}, {"allow_commands": False})[0] == "WARN"
    assert check_rule({"type": "custom_command", "run": "exit 1\nexit 0"}, {})[0] == "FAIL"
    assert "exit code 3 no" in check_rule({"type": "custom_command", "run": "echo no&& exit 3"}, {})[1]
    with pytest.raises(ValueError, match="does not stop"):
        read_rule({"type": "custom_command", "run": "! grep -r password config/\necho done"})


def test_a_size_rule_that_is_not_active_today_is_no_proof(check, incident):
    from rules import WEEK
    today = datetime.datetime.now(datetime.timezone.utc).weekday()
    incident(f"- type: blast_radius\n  max_lines: 1\n  block_days: {WEEK[(today + 3) % 7]}")
    assert check()[1] == "BLOCK"


def test_a_slow_command_is_stopped():
    import sys
    import time
    start = time.monotonic()
    command = f'"{sys.executable}" -c "import time; time.sleep(20)"'
    assert "did not finish" in check_rule({"type": "custom_command", "run": command, "timeout": 1}, {})[1]
    assert time.monotonic() - start < 10


@pytest.mark.parametrize("code,expected", [(200, "PASS"), (401, "PASS"), (404, "FAIL"), (503, "FAIL")])
def test_health_address(code, expected):
    import http.server
    import threading

    class Answer(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(code)
            self.end_headers()

        def log_message(self, *args):
            pass
    server = http.server.HTTPServer(("127.0.0.1", 0), Answer)
    threading.Thread(target=server.handle_request, daemon=True).start()
    rule = {"type": "dependency", "url": f"http://127.0.0.1:{server.server_port}/health"}
    assert check_rule(rule, {})[0] == expected
    server.server_close()
    assert dependency_check.ping(rule["url"], 1)[0] is False


def test_a_crash_is_never_a_pass(check, incident, tests_xml, monkeypatch):
    import checks.incident_check as module
    monkeypatch.setattr(module, "check_rule", lambda *a: 1 / 0)
    incident("- type: min_pass_rate\n  value: 10")
    code, decision, text = check("--tests", tests_xml(10))
    assert decision == "BLOCK" and "crashed" in text


# ─── Config ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("text", ["checks: {test: {}}", "checks: {tests: {min_pas_rate: 1}}", "checks: {tests: {min_pass_rate: high}}",
                                  "checks: {security: {block_on: ALL}}", "projekt: x", "- a", "a: [", "checks: {tests: {enabled: 'no'}}",
                                  "checks: {incidents: {dir: [x]}}", "checks: {incidents: {enabled: false}}",
                                  "checks: {k8s: {min_replicas: 9}}\nchecks: {}", "checks: {tests: {min_pass_rate: 0.95}}",
                                  "project: 2025-02-30\nchecks: {incidents: {dir: ''}}"])
def test_a_config_with_a_mistake_stops_the_check(check, tests_xml, tmp_path, text):
    (tmp_path / ".graveyard.yml").write_text(text, encoding="utf-8")
    code, decision, printed = check("--tests", tests_xml(10))
    assert (code, decision) == (2, None) and "not a GO" in printed


def test_a_missing_config_file_stops_the_check(check):
    assert check("--config", "missing.yml")[0] == 2


@pytest.mark.parametrize("folder", ["stories", "incidents"])
def test_a_missing_incident_folder_from_the_config_stops_the_check(check, tests_xml, tmp_path, folder):
    (tmp_path / ".graveyard.yml").write_text(f"checks: {{incidents: {{dir: {folder}}}}}", encoding="utf-8")
    assert check("--tests", tests_xml(10))[0] == 2


def test_incidents_beside_a_config_in_another_folder_are_not_forgotten(check, tests_xml, tmp_path):
    (tmp_path / "ops/incidents").mkdir(parents=True)
    (tmp_path / "ops/g.yml").write_text("project: x", encoding="utf-8")
    code, decision, text = check("--config", "ops/g.yml", "--tests", tests_xml(10))
    assert code == 2 and "nobody would read" in text


@pytest.mark.parametrize("option", ["--tests", "--k8s-dir", "--image", "--namespace", "--base", "--config"])
def test_an_empty_option_stops_the_check(check, option):
    assert check(option, "")[0] == 2


@pytest.mark.parametrize("report", [None, "", "# Incident: Only text\n"])
@pytest.mark.parametrize("config", ["project: x", "checks: {incidents: {required: true}}"])
def test_no_rule_at_all_is_not_a_go(strict_check, manifest, tmp_path, report, config):
    (tmp_path / ".graveyard.yml").write_text(config, encoding="utf-8")
    if report is not None:
        (tmp_path / "incidents").mkdir()
    if report:
        (tmp_path / "incidents/a.md").write_text(report, encoding="utf-8")
    code, decision, text = strict_check("--k8s-dir", manifest())
    assert (code, decision) == (1, "BLOCK") and "required: false" in text


def test_a_project_can_say_that_it_has_no_incidents(strict_check, manifest, tmp_path):
    (tmp_path / ".graveyard.yml").write_text("checks: {incidents: {required: false}}", encoding="utf-8")
    code, decision, text = strict_check("--k8s-dir", manifest())
    assert (code, decision) == (0, "GO") and "not checked: Incident Gates" in text
    assert strict_check()[1] == "BLOCK"  # nothing at all is still no proof


def test_no_incidents_needs_a_clear_word(strict_check, manifest, tmp_path):
    (tmp_path / ".graveyard.yml").write_text("checks: {incidents: {required: 'false'}}", encoding="utf-8")
    assert strict_check("--k8s-dir", manifest())[0] == 2


def test_a_config_with_the_wrong_ending_stops_the_check(check, tests_xml, tmp_path):
    (tmp_path / ".graveyard.yaml").write_text("project: x", encoding="utf-8")
    assert check("--tests", tests_xml(10))[0] == 2


def test_a_crash_of_the_program_is_not_a_go(check, tests_xml, monkeypatch):
    import graveyard
    monkeypatch.setattr(graveyard, "decide", lambda results: 1 / 0)
    code, decision, text = check("--tests", tests_xml(10))
    assert (code, decision) == (2, None) and "not a GO" in text


def test_github_gets_the_decision(check, tests_xml, monkeypatch, tmp_path):
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "out"))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary"))
    check()
    check("--tests", tests_xml(10))
    assert (tmp_path / "out").read_text(encoding="utf-8") == "decision=BLOCK\ndecision=GO\n"
    assert "| Tests |" in (tmp_path / "summary").read_text(encoding="utf-8")
