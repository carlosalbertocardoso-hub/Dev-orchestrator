"""Read-only watchdog for GitHub dispatch attempts. Never retries a live run."""
from datetime import datetime

def classify(run, now, *, timeout_seconds=3600):
    if timeout_seconds <= 0:
        raise ValueError("timeout must be positive")
    if run["status"] == "completed":
        return None
    stamp = run.get("updated_at") or run.get("created_at")
    try:
        updated = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        age = (now - updated).total_seconds()
    except (AttributeError, TypeError, ValueError):
        return {"run_id": run["id"], "reason": "unknown_timestamp", "action": "reconcile_run"}
    if age >= timeout_seconds:
        return {"run_id": run["id"], "reason": "stale_run", "action": "reconcile_run"}
    return None
