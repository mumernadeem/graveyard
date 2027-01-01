"""
Health of the services that a deploy depends on.
"""
import time
import urllib.error
import urllib.request


def ping(url, timeout=5.0):
    """Ask a health address once. Returns (healthy, short text, seconds)."""
    start = time.monotonic()
    request = urllib.request.Request(url, headers={"User-Agent": "graveyard"})
    try:
        with urllib.request.urlopen(request, timeout=float(timeout)) as answer:
            code = answer.status
    except urllib.error.HTTPError as e:
        code = e.code
    except Exception as e:  # no connection, no such name, too slow, bad certificate
        return False, str(getattr(e, "reason", None) or e or type(e).__name__), time.monotonic() - start
    seconds = time.monotonic() - start
    # 401 and 403 mean that the service works but wants a login.
    return code < 400 or code in (401, 403), f"HTTP {code}, {seconds:.1f}s", seconds


def run_dependency_check(cfg):
    """Ask every address in the config."""
    urls = cfg.get("urls") or []
    if not urls:
        return {"status": "SKIP", "message": "No addresses in the config"}
    texts, status = [], "PASS"
    for entry in urls:
        entry = entry if isinstance(entry, dict) else {"url": str(entry)}
        healthy, text, seconds = ping(entry["url"], entry.get("timeout", 5))
        texts.append(f"{entry.get('name', entry['url'])}: {text}")
        if not healthy:
            status = "FAIL"
        elif seconds > float(cfg.get("warn_latency", 3)) and status == "PASS":
            status = "WARN"
            texts[-1] += " (slow)"
    return {"status": status, "message": ", ".join(texts)}
