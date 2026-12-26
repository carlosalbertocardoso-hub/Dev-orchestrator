"""Bring up the two open models of the internal search on this machine, in one order.

    python3 -m orchestrator.local_models FOLDER        # downloads once, then starts both servers
    python3 -m orchestrator.local_models FOLDER --stop

Everything comes from Docker Hub, pinned by digest and checked while it is read, free and without accounts. It needs
root (chroot), 4 GB of disk and 6 GB of memory. The servers listen on this machine only.
"""

import argparse
import hashlib
import json
import os
import signal
import subprocess
import sys
import tarfile
import time
import urllib.request
from pathlib import Path

from .data_contract import require

REGISTRY = "https://registry-1.docker.io/v2"
ACCEPT = ", ".join(f"application/vnd.{kind}+json" for kind in (
    "oci.image.manifest.v1", "docker.distribution.manifest.v2"))
RUNNER = ("docker/model-runner", "sha256:7414b4398da49a96ce431db3b6fb306b53e2906ef720cb2e29258c74fb4dca0f")
MODELS = {  # name: (repository, manifest, port, server options)
    "rerank": ("ai/qwen3-reranker", "sha256:bcf5005067bd62a99a68d91e15f23bcc7f1d48706c81d7c97e4f7323e337c35c",
               8091, ["--reranking", "-c", "4096", "-ub", "4096", "-b", "4096"]),
    "judge": ("ai/qwen3", "sha256:8cd2927dc3a33531aa57f2479e2dcfb16e3bf53e31de561a612fcbc3cf6a6893",
              8092, ["-c", "4096", "--parallel", "1", "--jinja"]),
}


def fetch(url, headers):
    return urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=900)


def layers(repository, digest):
    """The layers of a pinned manifest, after checking it is the pinned one, and the headers to read them."""
    url = f"https://auth.docker.io/token?service=registry.docker.io&scope=repository:{repository}:pull"
    with fetch(url, {}) as answer:
        headers = {"Authorization": "Bearer " + json.load(answer)["token"], "Accept": ACCEPT}
    with fetch(f"{REGISTRY}/{repository}/manifests/{digest}", headers) as answer:
        body = answer.read()
    require("sha256:" + hashlib.sha256(body).hexdigest() == digest, "manifest_digest")
    return json.loads(body)["layers"], headers


def download(url, headers, digest, path):
    """Write the blob, and keep it only if it is what its digest says."""
    seen, part = hashlib.sha256(), path.with_name(path.name + ".part")
    with fetch(url, headers) as answer, part.open("wb") as handle:
        while block := answer.read(1 << 20):
            handle.write(block)
            seen.update(block)
    require("sha256:" + seen.hexdigest() == digest, "blob_digest")
    part.replace(path)


def install(folder):
    root = folder / "root"
    root.mkdir(parents=True, exist_ok=True)
    if not (root / "app" / "llama-server").exists():
        found, headers = layers(*RUNNER)
        for layer in found:
            path = folder / "layer.tar.gz"
            download(f"{REGISTRY}/{RUNNER[0]}/blobs/{layer['digest']}", headers, layer["digest"], path)
            with tarfile.open(path) as archive:
                archive.extractall(root, filter="tar")
            path.unlink()
        (root / "app" / "libggml-vulkan.so").unlink(missing_ok=True)  # there is no GPU here
    for name, (repository, digest, _, _) in MODELS.items():
        path = root / f"{name}.gguf"
        if not path.exists():
            found, headers = layers(repository, digest)
            weights = max(found, key=lambda layer: layer["size"])
            download(f"{REGISTRY}/{repository}/blobs/{weights['digest']}", headers, weights["digest"], path)
    return root


def healthy(port):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5) as answer:
            return answer.status == 200
    except OSError:
        return False


def start(folder, root, wait=300):
    (root / "proc").mkdir(exist_ok=True)
    if not (root / "proc" / "self").exists():
        subprocess.run(["mount", "-t", "proc", "proc", str(root / "proc")], check=True)
    for name, (_, _, port, options) in MODELS.items():
        if healthy(port):
            continue
        command = ["chroot", str(root), "/usr/bin/env", "-C", "/app", "LD_LIBRARY_PATH=/app", "/app/llama-server",
                   "-m", f"/{name}.gguf", "--host", "127.0.0.1", "--port", str(port),
                   "--threads", str(os.cpu_count() or 4), *options]
        with (folder / f"{name}.log").open("wb") as log:
            process = subprocess.Popen(command, stdout=log, stderr=log, start_new_session=True)
        (folder / f"{name}.pid").write_text(str(process.pid), encoding="utf-8")
    deadline = time.monotonic() + wait
    while not all(healthy(model[2]) for model in MODELS.values()):
        require(time.monotonic() < deadline, "servers_not_ready")
        time.sleep(3)


def stop(folder):
    for name in MODELS:
        path = folder / f"{name}.pid"
        if path.exists():
            try:
                os.kill(int(path.read_text(encoding="utf-8")), signal.SIGTERM)
            except (ProcessLookupError, ValueError):
                pass
            path.unlink()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folder", type=Path)
    parser.add_argument("--stop", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.stop:
            stop(args.folder)
        else:
            start(args.folder, install(args.folder))
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError, tarfile.TarError) as error:
        print(f"local models refused: {error}", file=sys.stderr)
        return 2
    print("stopped" if args.stop else "ready: " + " ".join(f"http://127.0.0.1:{m[2]}" for m in MODELS.values()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
