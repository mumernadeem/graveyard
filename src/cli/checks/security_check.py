"""
Vulnerability scan of an image with Trivy.
"""
import json
import shutil
import subprocess

from rules import SEVERITIES


def at_or_above(severity):
    return SEVERITIES[SEVERITIES.index(severity):]


def scan(image):
    """Return (counts by severity, None) or (None, reason)."""
    if not shutil.which("trivy"):
        return None, "Trivy is not installed, see https://trivy.dev"
    try:
        # The options for severities win over a trivy.yaml or a variable that would hide something.
        proc = subprocess.run(["trivy", "image", "--format", "json", "--scanners", "vuln", "--quiet", "--ignore-unfixed=false",
                               "--severity", ",".join(["UNKNOWN", *SEVERITIES]), image],
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900)
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, f"Trivy did not finish: {e}"
    if proc.returncode != 0:
        return None, f"Trivy failed: {(proc.stderr.strip().splitlines() or ['no message'])[-1][:200]}"
    try:
        answer = json.loads(proc.stdout)
        results = answer.get("Results")
        if not results:
            return None, "Trivy found nothing that it can check in this image"
        if ((answer.get("Metadata") or {}).get("OS") or {}).get("EOSL"):
            return None, "the system in this image is too old and gets no security data any more"
        counts = dict.fromkeys(["UNKNOWN", *SEVERITIES], 0)
        for result in results:
            for found in result.get("Vulnerabilities") or []:
                severity = str(found.get("Severity")).upper()
                counts[severity if severity in counts else "UNKNOWN"] += 1
    except (ValueError, AttributeError, TypeError) as e:
        return None, f"the answer of Trivy cannot be read: {e}"
    return counts, None


def broken_limits(counts, block_on=None, max_high=None):
    """The limits that are exceeded, as short texts."""
    broken = []
    if block_on:
        broken += [f"{counts[s]} {s}" for s in at_or_above(block_on) + (["UNKNOWN"] if block_on == "LOW" else []) if counts[s]]
    if max_high is not None and counts["HIGH"] > max_high:
        broken.append(f"{counts['HIGH']} HIGH, at most {max_high} allowed")
    return broken


def run_security_check(image, cfg):
    """Scan the image. The result has 'counts' if the scan worked."""
    if not image:
        return {"status": "SKIP", "message": "No image given (use --image)"}
    counts, problem = scan(image)
    if problem:
        return {"status": "FAIL", "message": f"{image} was not scanned: {problem}"}
    text = ", ".join(f"{counts[s]} {s.lower()}" for s in [*reversed(SEVERITIES), "UNKNOWN"] if s != "UNKNOWN" or counts[s])
    broken = broken_limits(counts, cfg["block_on"], cfg["max_high"])
    if broken:
        return {"status": "FAIL", "message": f"{text} (blocked: {'; '.join(broken)})", "counts": counts}
    if counts["UNKNOWN"] or (cfg["warn_on"] and broken_limits(counts, cfg["warn_on"])):
        return {"status": "WARN", "message": text, "counts": counts}
    return {"status": "PASS", "message": text, "counts": counts}
