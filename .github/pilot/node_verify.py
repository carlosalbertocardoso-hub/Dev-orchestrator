"""Bounded Node.js/TypeScript verification for one-shot dispatch.

Dependencies come from the base commit's lockfile, installed with no lifecycle
scripts before any generated file exists. Tests then run with the repository's
own test script, in the same locked-down container as Python, without network.
"""

import json
import os
import posixpath
import re
import subprocess
import tempfile

IMAGE = "node@sha256:57701ab7c5e907b8a28c043c4ae5dad66156fc2016bc05602f07d688cf2c0202"  # 24-bookworm-slim
REGISTRY = "https://registry.npmjs.org/"
TEST_SCRIPT = re.compile(r"(node|tsx) --test(?: [A-Za-z0-9_][A-Za-z0-9_./*-]*)+")
TEST_FILE = re.compile(r"\.(test|spec)\.tsx?$")
SOURCE_FILE = re.compile(r"\.tsx?$")
ENVIRONMENT = ("HOME=/tmp", "npm_config_cache=/tmp/npm", "npm_config_update_notifier=false")
LIMITS = dict(memory="2g", pids=256, cpus="2", tmp="256m")

PROBE = """
const fs = require('fs'), os = require('os')
const writable = p => { try { fs.writeFileSync(p, ''); return true } catch { return false } }
console.log(JSON.stringify({
  unprivileged: process.getuid() !== 0,
  only_loopback: fs.readdirSync('/sys/class/net').join() === 'lo',
  code_read_only: !writable('/work/probe'),
  root_read_only: !writable('/probe'),
  no_docker_socket: !fs.existsSync('/var/run/docker.sock'),
  no_runner_variables: !Object.keys(process.env).some(k =>
    /^(GITHUB|RUNNER|ACTIONS|CLAUDE)|TOKEN|SECRET/.test(k)),
}))
"""


class Unsupported(ValueError):
    """The repository cannot be verified by this harness."""


def check_package(package, lock):
    """Return the test tool, or refuse anything this harness cannot run safely."""
    try:
        package, lock = json.loads(package), json.loads(lock)
        script = TEST_SCRIPT.fullmatch(package["scripts"]["test"])
        entries = lock["packages"]
        external = [entry for name, entry in entries.items() if name]
    except (TypeError, ValueError, KeyError, AttributeError):
        raise Unsupported("package_unreadable")
    if not script:
        raise Unsupported("unsupported_test_script")
    if "workspaces" in package or not all(
            not e.get("link") and (e.get("inBundle") or (
                str(e.get("resolved", "")).startswith(REGISTRY) and e.get("integrity")))
            for e in external):
        raise Unsupported("unsupported_dependency_source")
    return script.group(1)


def imports_subject(test_path, content, subjects):
    """True when a test names one of the declared source files in an import."""
    for target in re.findall(r"""(?:\bfrom|\bimport)\s*\(?\s*['"]([^'"\n]+)['"]""", content):
        if target.startswith("@/"):
            path = "src/" + target[2:]
        elif target.startswith("."):
            path = posixpath.normpath(posixpath.join(posixpath.dirname(test_path), target))
        else:
            continue
        if any(path in (s, s.rsplit(".", 1)[0]) for s in subjects):
            return True
    return False


def install(directory):
    """`npm ci` from the lockfile alone: network, but no repository code and no scripts."""
    name = "orch-" + os.urandom(8).hex()
    user = f"{os.getuid()}:{os.getgid()}" if os.getuid() else "65534:65534"
    command = ["docker", "run", "--rm", "--name", name, "--read-only", "--tmpfs", "/tmp:size=64m",
               "--user", user, "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
               "--pids-limit", "512", "--memory", "2g", "--env", "HOME=/tmp",
               "--env", "npm_config_cache=/work/.cache", "--volume", directory + ":/work",
               "--workdir", "/work", "--entrypoint", "npm", IMAGE,
               "ci", "--ignore-scripts", "--no-audit", "--no-fund"]
    try:
        return subprocess.run(command, capture_output=True, timeout=300).returncode == 0
    except subprocess.TimeoutExpired:
        return False
    finally:
        subprocess.run(["docker", "rm", "--force", name], capture_output=True)


def counts(code, out):
    """Totals of the TAP summary. Reported by processes that run generated code."""
    found = {key: re.findall(rf"^# {key} (\d+)$", out, re.M) for key in ("tests", "pass", "fail")}
    return dict({k: int(v[-1]) if v else None for k, v in found.items()}, exit_code=code)


def verify(repo, manifest, files, sandbox, export, isolated_probe, inside):
    checks, isolated = isolated_probe(IMAGE, "node", PROBE)
    data = {"isolation": checks, "status": "blocked_no_isolation", "harness": "node-test"}
    if not isolated:
        return data
    limits, subjects = manifest["limits"], manifest["acceptance"]["subjects"]
    tests = [path for path in files if TEST_FILE.search(path)]
    with tempfile.TemporaryDirectory() as parent:
        os.chmod(parent, 0o755)
        modules, base = os.path.join(parent, "install"), os.path.join(parent, "base")
        for folder in (modules, base):
            os.mkdir(folder)
        export(repo, [], {}, base)
        raw = {}
        for name in ("package.json", "package-lock.json"):
            with open(os.path.join(base, name), "rb") as handle:
                raw[name] = handle.read()
            with open(os.path.join(modules, name), "wb") as handle:
                handle.write(raw[name])
        tool = check_package(raw["package.json"], raw["package-lock.json"])
        os.chmod(modules, 0o777)
        if not install(modules):
            data["status"] = "blocked_install"
            return data
        installed = os.path.join(modules, "node_modules")
        os.makedirs(installed, exist_ok=True)
        subprocess.run(["chmod", "-R", "a+rX,go-w", installed], check=True)

        trees = {"base": base}
        # An update keeps its base version there; otherwise the subject is replaced by a stub.
        stubs = [] if manifest.get("update_files") else [s for s in subjects if s not in files]
        for name, extra in (("full", files), ("without_subjects", {p: files[p] for p in tests})):
            trees[name] = os.path.join(parent, name)
            os.mkdir(trees[name])
            export(repo, [], extra, trees[name])
        for subject in stubs:
            if not inside(trees["without_subjects"], subject):
                raise Unsupported("symlinked_path")
            with open(os.path.join(trees["without_subjects"], subject), "w", encoding="utf-8") as handle:
                handle.write("export {}\n")
        for tree in trees.values():
            os.mkdir(os.path.join(tree, "node_modules"))

        def run(tree, entrypoint, arguments, timeout=240):
            return sandbox(trees[tree], arguments, timeout=timeout, image=IMAGE, entrypoint=entrypoint,
                           mounts=(installed + ":/work/node_modules:ro",),
                           env=ENVIRONMENT + ("NODE_OPTIONS=--test-reporter=tap",), **LIMITS)

        def alone(tree, path):
            runner = ["node_modules/tsx/dist/cli.mjs"] if tool == "tsx" else []
            return counts(*run(tree, "node", runner + ["--test", path])[:2])

        data["existing_tests"] = counts(*run("base", "npm", ["test", "--silent"])[:2])
        data["all_tests"] = counts(*run("full", "npm", ["test", "--silent"])[:2])
        data["new_tests"] = [alone("full", path) for path in tests]
        data["new_tests_need_subject"] = all(
            r["exit_code"] != 0 for r in (alone("without_subjects", path) for path in tests))
        data["typecheck"] = None
        if os.path.exists(os.path.join(installed, "typescript/bin/tsc")) and os.path.exists(
                os.path.join(base, "tsconfig.json")):
            data["typecheck"] = {tree: run(tree, "node", [
                "node_modules/typescript/bin/tsc", "--noEmit", "--incremental", "false",
                "-p", "tsconfig.json"])[0] for tree in ("base", "full")}

    before, after, new = data["existing_tests"], data["all_tests"], data["new_tests"]
    types = data["typecheck"]
    passed = (before["exit_code"] == 0 and before["fail"] == 0 and before["tests"] == limits["baseline_tests"]
              and after["exit_code"] == 0 and after["fail"] == 0
              and (after["tests"] or 0) >= limits["baseline_tests"] + limits["min_new_tests"]
              and new and all(r["exit_code"] == 0 and r["fail"] == 0 for r in new)
              and sum(r["pass"] or 0 for r in new) >= limits["min_new_tests"]
              and data["new_tests_need_subject"]
              and not (types and types["base"] == 0 and types["full"] != 0))
    data["status"] = "passed" if passed else "failed"
    return data
