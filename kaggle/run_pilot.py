"""Launch one private, time-bounded Kaggle ML experiment and collect its outputs."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time

def cli(*args):
    result = subprocess.run(["kaggle", *args], text=True, capture_output=True,
                            timeout=90, check=False)
    if result.returncode:
        detail = (result.stdout + "\n" + result.stderr).lower()
        if "malformed" in detail or "legacy api key" in detail:
            reason = "credential format rejected"
        elif "authentication required" in detail or "invalid credentials" in detail:
            reason = "credentials not accepted"
        elif re.search(r"\b(401|403)\b", detail):
            reason = "HTTP authentication or permission denied"
        elif "certificate" in detail or "connection" in detail or "timeout" in detail:
            reason = "network or TLS connection failed"
        else:
            reason = "unclassified CLI error"
        # Never emit raw CLI output for a failed authenticated request.
        raise RuntimeError(f"Kaggle {args[0]}: {reason} (exit {result.returncode}).")
    return result.stdout

def normalize_credentials():
    raw = os.environ.get("KAGGLE_API_TOKEN", "").strip()
    if not raw:
        raise SystemExit("AUTH_MISSING: repository secret KAGGLE_API_TOKEN is empty.")
    wrapped = re.fullmatch(r'(?:export\s+)?KAGGLE_API_TOKEN\s*=\s*["\x27]?(KGAT_[0-9A-Fa-f]{32})["\x27]?', raw)
    if wrapped:
        raw = wrapped.group(1)
    elif len(raw) > 1 and raw[0] == raw[-1] and raw[0] in ('"', "'"):
        raw = raw[1:-1].strip()
    if re.fullmatch(r"KGAT_[0-9A-Fa-f]{32}", raw):
        os.environ["KAGGLE_API_TOKEN"] = raw
        print("AUTH_FORMAT_OK: Kaggle access token.")
        return
    if raw.startswith("{"):
        try:
            creds = json.loads(raw)
            username, key = creds.get("username"), creds.get("key")
            if isinstance(username, str) and re.fullmatch(r"[A-Za-z0-9_-]+", username) and isinstance(key, str) and re.fullmatch(r"[0-9A-Fa-f]{32}", key):
                os.environ["KAGGLE_USERNAME"] = username
                os.environ["KAGGLE_KEY"] = key
                del os.environ["KAGGLE_API_TOKEN"]
                print("AUTH_FORMAT_OK: legacy JSON credentials.")
                return
        except (ValueError, AttributeError):
            pass
    raise SystemExit("AUTH_BAD_FORMAT: use the complete KGAT_ token, not its label, a partial key or an unrelated value.")

def main():
    normalize_credentials()
    out = Path("results")
    out.mkdir(exist_ok=True)
    quota = cli("quota")
    (out / "quota-before.txt").write_text(quota)
    print("AUTH_OK: authenticated quota request succeeded.")
    config = cli("config", "view")
    match = re.search(r"(?im)^\s*(?:-\s*)?username\s*:\s*([A-Za-z0-9_-]+)\s*$", config)
    if not match:
        raise SystemExit("AUTH_OK but automatic username resolution failed.")
    owner = match.group(1)
    accelerator = os.environ.get("ACCELERATOR", "gpu")
    if accelerator not in ("cpu", "gpu"):
        raise SystemExit("Invalid accelerator")
    run = os.environ["GITHUB_RUN_ID"]
    attempt = os.environ["GITHUB_RUN_ATTEMPT"]
    if not run.isdigit() or not attempt.isdigit():
        raise SystemExit("Invalid run identifier")
    slug = f"dev-orchestrator-pilot-{run}-{attempt}"
    ref = f"{owner}/{slug}"
    try:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            shutil.copyfile(Path(__file__).with_name("benchmark.py"), folder / "benchmark.py")
            meta = {"id": ref, "title": slug, "code_file": "benchmark.py",
                    "language": "python", "kernel_type": "script", "is_private": True,
                    "enable_gpu": accelerator == "gpu", "enable_internet": False,
                    "dataset_sources": [], "competition_sources": [], "kernel_sources": []}
            (folder / "kernel-metadata.json").write_text(json.dumps(meta))
            args = ["kernels", "push", "-p", tmp, "--timeout", "300"]
            if accelerator == "gpu":
                args += ["--accelerator", "NvidiaTeslaT4"]
            response = cli(*args)
            if "error" in response.lower():
                raise RuntimeError("Kaggle rejected the notebook push; inspect Kaggle account.")
        deadline = time.monotonic() + 900
        while time.monotonic() < deadline:
            status = cli("kernels", "status", ref)
            (out / "status.txt").write_text(status)
            match = re.search(r"KernelWorkerStatus\.([A-Z_]+)", status, re.I)
            state = match.group(1).upper() if match else status.strip().split()[-1].strip(".").upper() if status.strip() else ""
            if state == "COMPLETE":
                break
            if state in {"ERROR", "FAILED", "CANCELLED", "CANCELED"}:
                raise RuntimeError(f"Kaggle run ended with {state}")
            time.sleep(20)
        else:
            raise TimeoutError("Polling deadline reached; remote notebook has its own 300s execution timeout.")
        cli("kernels", "output", ref, "-p", str(out), "--file-pattern", "benchmark[.]json$")
        report = json.loads((out / "benchmark.json").read_text())
        if report.get("schema") != 1 or "ml_digits" not in report:
            raise RuntimeError("Invalid benchmark output")
        if accelerator == "gpu" and report.get("gpu_count", 0) < 1:
            raise RuntimeError("Requested GPU but Kaggle allocated no GPU")
        print("Kaggle benchmark collected successfully.")
    finally:
        try:
            (out / "quota-after.txt").write_text(cli("quota"))
        except Exception:
            print("Final quota query failed.")

if __name__ == "__main__":
    main()
