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
        raise RuntimeError(f"Kaggle {args[0]} command failed (exit {result.returncode}).")
    return result.stdout

def main():
    if not os.environ.get("KAGGLE_API_TOKEN"):
        raise SystemExit("Configure repository secret KAGGLE_API_TOKEN.")
    # The official CLI resolves the authenticated username from the API token.
    # Do not print or persist the raw configuration output.
    config = cli("config", "view")
    match = re.search(r"(?im)^\s*(?:-\s*)?username\s*:\s*([A-Za-z0-9_-]+)\s*$", config)
    if not match:
        raise SystemExit("Could not resolve the Kaggle username from the token.")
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
    out = Path("results")
    out.mkdir(exist_ok=True)
    (out / "quota-before.txt").write_text(cli("quota"))
    try:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            shutil.copyfile(Path(__file__).with_name("benchmark.py"), folder / "benchmark.py")
            meta = {"id": ref, "title": slug, "code_file": "benchmark.py",
                    "language": "python", "kernel_type": "script", "is_private": True,
                    "enable_gpu": accelerator == "gpu", "enable_internet": False,
                    "dataset_sources": [], "competition_sources": [], "kernel_sources": []}
            (folder / "kernel-metadata.json").write_text(json.dumps(meta))
            response = cli("kernels", "push", "-p", tmp, "--timeout", "300")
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
