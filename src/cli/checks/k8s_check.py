"""
Kubernetes manifests: a few basic checks, and the facts for incident rules.
"""
import json
import os

import yaml

from fileio import PlainLoader, read_text, why

WITH_REPLICAS = ("Deployment", "StatefulSet", "ReplicaSet", "ReplicationController", "Rollout")
LONG_RUNNING = WITH_REPLICAS + ("DaemonSet",)
WORKLOADS = LONG_RUNNING + ("Job", "CronJob", "Pod")
ONLY_DESCRIBE = ("CustomResourceDefinition", "ClusterPolicy", "Policy")  # they contain examples, not programs
NOT_RENDERED = ("kustomization.yaml", "kustomization.yml", "kustomization", "chart.yaml")


class ManifestError(ValueError):
    """The manifests cannot be read, so nothing can be said about them."""


def manifest_files(path):
    """All manifests at a path. Raises ManifestError if there is nothing to read."""
    if not os.path.exists(path):
        raise ManifestError(f"path not found: {path}")
    if os.path.isfile(path):
        found = [path]
    else:
        found = sorted(os.path.join(root, name) for root, _, names in os.walk(path) for name in names
                       if name.lower().endswith((".yaml", ".yml", ".json")) or name.lower() in NOT_RENDERED)
    if not found:
        raise ManifestError(f"no .yaml, .yml or .json files in {path}")
    for file in found:
        if os.path.basename(file).lower() in NOT_RENDERED:
            raise ManifestError(f"{os.path.basename(file)} changes the other files. Render them first, "
                                "with 'kubectl kustomize' or 'helm template', and check the result")
    return found


def _objects(path):
    name = os.path.basename(path)
    try:
        text = read_text(path)
        documents = [json.loads(text)] if name.lower().endswith(".json") else list(yaml.load_all(text, Loader=PlainLoader))
    except (yaml.YAMLError, ValueError, OSError, RecursionError) as e:
        raise ManifestError(f"cannot read {name}: {why(e)}. For Helm, check the output of 'helm template'") from e
    for document in documents:
        if document is None:
            continue
        if not isinstance(document, dict):
            raise ManifestError(f"{name} contains something that is not a Kubernetes object")
        items = document.get("items")
        if str(document.get("kind", "")).endswith("List") and isinstance(items, list):
            yield from (item for item in items if isinstance(item, dict))
        else:
            yield document


def _dict(value):
    """An empty value is an empty dictionary. Everything else must be one."""
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise TypeError(f"'{value}' is in the wrong place")
    return value


def _container(raw):
    c = _dict(raw)
    return {"name": str(c.get("name", "?")), "image": str(c.get("image") or ""),
            "limits": _dict(_dict(c.get("resources")).get("limits")), "requests": _dict(_dict(c.get("resources")).get("requests")),
            "missing_probes": [p for p in ("livenessProbe", "readinessProbe") if not c.get(p)]}


def _workload(kind, spec, meta):
    pod = spec
    if kind == "CronJob":
        pod = _dict(_dict(spec["jobTemplate"])["spec"])
    if kind != "Pod":
        pod = _dict(_dict(pod["template"])["spec"])
    replicas = None
    if kind in WITH_REPLICAS:
        replicas = 1 if spec.get("replicas") is None else spec["replicas"]  # Kubernetes runs 1 without a number
    elif kind == "Pod" and "helm.sh/hook" not in _dict(meta.get("annotations")):  # a hook runs once
        replicas = 1
    if not pod["containers"]:
        raise KeyError("containers")
    return {"kind": kind, "replicas": replicas, "containers": [_container(c) for c in pod["containers"]],
            "init_containers": [_container(c) for c in pod.get("initContainers") or []]}


def _starts_containers(value):
    if isinstance(value, dict):
        return any(key in ("containers", "container", "script") and "image" in str(part) or _starts_containers(part)
                   for key, part in value.items())
    return isinstance(value, list) and any(_starts_containers(part) for part in value)


def _belongs_to_others(kind, meta):
    """Objects that are not a deploy of their own."""
    owned = any(_dict(owner).get("controller") for owner in meta.get("ownerReferences") or [])
    hooks = str(_dict(meta.get("annotations")).get("helm.sh/hook", "")).replace(" ", "").split(",")
    # Pods and ReplicaSets that a Deployment made: the Deployment is checked. Helm tests never run in a deploy.
    return (owned and kind in ("Pod", "ReplicaSet")) or any(h in ("test", "test-success", "test-failure") for h in hooks)


def _scaler(kind, spec):
    """Return (kind, name, smallest number of copies) for an autoscaler."""
    target = _dict(spec["scaleTargetRef"])
    if kind == "HorizontalPodAutoscaler":
        least = spec.get("minReplicas")
        return target["kind"], target["name"], 1 if least is None else least
    idle = spec.get("idleReplicaCount")  # KEDA goes down to 0 if nobody says something else
    return target.get("kind") or "Deployment", target["name"], idle if idle is not None else spec.get("minReplicaCount") or 0


def read_manifests(path):
    """Return (workloads, names of objects that start containers but have an unknown kind)."""
    workloads, unknown, scalers = [], [], []
    for file in manifest_files(path):
        for item in _objects(file):
            kind, name = str(item.get("kind")), "?"
            try:
                spec, meta = item.get("spec"), _dict(item.get("metadata"))
                name, namespace = str(meta.get("name", "?")), meta.get("namespace")
                if _belongs_to_others(kind, meta):
                    continue
                if kind in ("HorizontalPodAutoscaler", "ScaledObject"):
                    scalers.append((namespace, *_scaler(kind, _dict(spec))))
                elif kind == "Rollout" and "template" not in _dict(spec):
                    unknown.append(f"{kind} {name}")
                elif kind in WORKLOADS:
                    workloads.append({"name": name, "namespace": namespace, **_workload(kind, _dict(spec), meta)})
                elif kind not in ONLY_DESCRIBE and isinstance(spec, dict) and ("replicas" in spec or _starts_containers(spec)):
                    unknown.append(f"{kind} {name}")
            except (KeyError, TypeError, AttributeError) as e:
                raise ManifestError(f"{os.path.basename(file)}: {kind} {name} is not complete ({type(e).__name__}: {e})") from e
    for w in workloads:
        # The autoscaler decides about the number, not the manifest. If only one of both has a
        # namespace, they may or may not belong together, so the smallest number counts.
        found = [(space, least) for space, kind, name, least in scalers if (kind, name) == (w["kind"], w["name"])]
        sure = [least for space, least in found if space == w["namespace"]] or [w["replicas"]]
        maybe = [least for space, least in found if space != w["namespace"] and None in (space, w["namespace"])]
        if all(isinstance(number, int) for number in sure + maybe):
            w["replicas"] = min(sure + maybe)
        elif found:
            w["replicas"] = next(number for number in sure + maybe if not isinstance(number, int))
    return workloads, unknown


def label(workload):
    return f"{workload['kind']} {workload['name']}"


def too_few_replicas(workloads, least):
    return [f"{label(w)} has {w['replicas']}" for w in workloads if w["replicas"] is not None
            and (not isinstance(w["replicas"], int) or isinstance(w["replicas"], bool) or w["replicas"] < least)]


def image_problem(image):
    """Say why an image is not one fixed version, or return None."""
    if not image or image[-1] in ":@" or any(sign in image for sign in "${} "):
        return "the name is not filled in"
    if "@" in image:
        return None
    name = image.rsplit("/", 1)[-1]
    return "no tag" if ":" not in name else "tag latest" if name.endswith(":latest") else None


def moving_images(workloads):
    return [f"{label(w)} uses {c['image'] or 'no image'} ({image_problem(c['image'])})" for w in workloads
            for c in w["containers"] + w["init_containers"] if image_problem(c["image"])]


def run_k8s_check(path, cfg):
    """Check the manifests at a path. The result has 'workloads' and 'unknown' if they could be read."""
    if not path:
        return {"status": "SKIP", "message": "No manifests given (use --k8s-dir)"}
    try:
        workloads, unknown = read_manifests(path)
    except ManifestError as e:
        return {"status": "FAIL", "message": f"Manifests could not be checked: {e}"}
    facts = {"workloads": workloads, "unknown": unknown}
    note = f". Not checked, unknown kind: {', '.join(unknown)}" if unknown else ""
    if not workloads:
        return {"status": "SKIP", "message": f"No workloads in the manifests{note}", **facts}

    problems = []
    namespace, least = cfg["namespace"], cfg["min_replicas"]
    if namespace:  # a manifest without a namespace is normal: kubectl, Helm or Argo CD sets it
        problems += [f"{label(w)} is for namespace {w['namespace']}, not {namespace}"
                     for w in workloads if w["namespace"] not in (None, namespace)]
    problems += [f"{text}, fewer than {least} replicas" for text in too_few_replicas(workloads, least)]
    if cfg["block_latest"]:
        problems += moving_images(workloads)
    for w in workloads:
        for c in w["containers"]:
            who = f"{label(w)}, container {c['name']}"
            if cfg["require_limits"] and not c["limits"]:
                problems.append(f"{who}: no resource limits")
            if cfg["require_probes"] and w["kind"] in LONG_RUNNING:
                problems += [f"{who}: no {probe}" for probe in c["missing_probes"]]
    if problems:
        return {"status": "FAIL", "message": "; ".join(problems) + note, **facts}
    return {"status": "PASS", "message": f"{len(workloads)} workloads checked{note}", **facts}
