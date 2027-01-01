"""
JUnit XML test results.
"""
import os
import xml.etree.ElementTree as ET

BAD = ("failures", "errors", "skipped")
OTHER_REPORTS = ("coverage", "report", "failsafe-summary", "testng-results")  # often beside JUnit files


class ResultError(ValueError):
    """The test results cannot be read."""


def _number(element, key):
    value = int(element.get(key) or 0)
    if value < 0:
        raise ValueError(f"{key}={value}")
    return value


def _bad(element, key):
    """
    Count failures, errors or skipped tests. Tools write them on different elements, and some
    forget them on the outer one. So at every element, the larger number counts: its own, or
    the sum of what is inside.
    """
    if element.tag == "testcase":
        return 1 if element.find({"failures": "failure", "errors": "error"}.get(key, key)) is not None else 0
    return max(_number(element, key), sum(_bad(child, key) for child in element))


def _tests(element):
    cases = len(element.findall(".//testcase"))
    return cases or _number(element, "tests") or sum(_tests(child) for child in element.findall("testsuite"))


def parse_junit_xml(path):
    """Return the numbers of one JUnit file, or None for a known report of another kind."""
    name = os.path.basename(path)
    try:
        root = ET.parse(path).getroot()
        if root.tag in OTHER_REPORTS:
            return None
        if root.tag not in ("testsuites", "testsuite"):
            raise ResultError(f"{name} is not a JUnit file")
        counts = {"tests": _tests(root), **{key: _bad(root, key) for key in BAD}}
    except ResultError:
        raise
    except (ET.ParseError, OSError, ValueError, LookupError, RecursionError) as e:
        raise ResultError(f"cannot read {name}: {e}") from e
    if counts["skipped"] > counts["tests"] or (not counts["tests"] and counts["failures"] + counts["errors"]):
        raise ResultError(f"the numbers in {name} do not fit together")
    return counts


def read_results(path):
    """Add up all JUnit files at a path. Returns (counts, names of other reports)."""
    if not os.path.exists(path):
        raise ResultError(f"path not found: {path}")
    files = [path] if os.path.isfile(path) else sorted(
        os.path.join(root, name) for root, _, names in os.walk(path) for name in names if name.lower().endswith(".xml"))
    total, others, used = dict.fromkeys(("tests", *BAD), 0), [], 0
    for file in files:
        counts = parse_junit_xml(file)
        if counts is None:
            others.append(os.path.basename(file))
            continue
        used += 1
        for key, value in counts.items():
            total[key] += value
    if not used:
        raise ResultError(f"no JUnit files in {path}")
    return total, others


def show_rate(passed, executed):
    """2499 of 2500 is 99.9%, never 100%."""
    return f"{int(passed * 1000 / executed) / 10:g}%"


def rate_reached(result, percent):
    """Compare without rounding."""
    return result["passed"] * 100 >= percent * result["executed"]


def summary(result):
    text = f"{result['passed']}/{result['executed']} passed, {show_rate(result['passed'], result['executed'])}"
    return text + (f", {result['skipped']} skipped" if result["skipped"] else "")


def run_test_check(path, cfg):
    """Check the pass rate. The result has 'passed', 'executed' and 'skipped' if tests were run."""
    if not path:
        return {"status": "SKIP", "message": "No test results given (use --tests)"}
    try:
        total, others = read_results(path)
    except ResultError as e:
        return {"status": "FAIL", "message": f"Test results could not be checked: {e}"}
    executed = total["tests"] - total["skipped"]
    if executed <= 0:
        return {"status": "FAIL", "message": f"No test was run ({total['skipped']} skipped)"}
    result = {"passed": max(0, executed - total["failures"] - total["errors"]), "executed": executed, "skipped": total["skipped"]}
    text = f"{summary(result)} (at least {cfg['min_pass_rate']}% needed)"
    if others:
        text += f". Not a test result: {', '.join(others)}"
    return {"status": "PASS" if rate_reached(result, cfg["min_pass_rate"]) else "FAIL", "message": text, **result}
