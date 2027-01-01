"""Build constants.json from the downloaded client scripts.zip using wows-sandbox-build-constants."""

import json
import os
import subprocess
import sys
import time

PROJECT_NAME = "wows-sandbox-build-constants"


def find_project(root):
    env = os.environ.get("WOWS_CONSTANTS_PROJECT")
    candidates = [env] if env else []
    candidates += [
        os.path.join(root, PROJECT_NAME),
        os.path.join(os.path.dirname(os.path.abspath(root)), PROJECT_NAME),
    ]
    for cand in candidates:
        if cand and os.path.isfile(os.path.join(cand, "build_constants.py")):
            return cand
    return None


def find_scripts_zip(client_dir):
    bin_dir = os.path.join(client_dir, "bin")
    if not os.path.isdir(bin_dir):
        return None, None
    builds = [d for d in os.listdir(bin_dir) if d.isdigit() and os.path.isdir(os.path.join(bin_dir, d))]
    for build in sorted(builds, key=int, reverse=True):
        path = os.path.join(bin_dir, build, "res", "scripts.zip")
        if os.path.isfile(path):
            return path, build
    return None, None


def _replay_version(out_dir, version):
    if version:
        return str(version)
    for name in ("wows_build.json", ".wows_build.json"):
        try:
            with open(os.path.join(out_dir, name), "r", encoding="utf-8") as f:
                value = str(json.load(f).get("version") or "")
            if value:
                return value
        except Exception:
            continue
    return None


def ensure_constants(out_dir, client_dir, mode_key, version=None, log=print, project_root=None):
    """Generate <out_dir>/replay/<version>/constants.json when this mode's scripts.zip changed."""
    out_dir = os.path.abspath(out_dir)
    client_dir = os.path.abspath(client_dir)
    zip_path, build = find_scripts_zip(client_dir)
    if not zip_path:
        log("constants: scripts.zip not found under {}, skipping".format(client_dir))
        return None
    ver = _replay_version(out_dir, version)
    if not ver:
        log("constants: replay version unknown (no version and no wows_build.json), skipping")
        return None
    out_path = os.path.join(out_dir, "replay", ver, "constants.json")
    marker_path = os.path.join(os.path.dirname(os.path.abspath(out_dir)), ".wows_constants.json")
    sig = {"build": build, "size": os.path.getsize(zip_path), "mtime": int(os.path.getmtime(zip_path))}

    marker = {}
    if os.path.isfile(marker_path):
        try:
            with open(marker_path, "r", encoding="utf-8") as f:
                marker = json.load(f)
        except Exception:
            marker = {}
    prev = marker.get(mode_key) or {}
    if (os.path.isfile(out_path) and prev.get("build") == build
            and prev.get("size") == sig["size"] and prev.get("mtime") == sig["mtime"]):
        log("constants.json already up to date for build {}, skipping".format(build))
        return out_path

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    project = find_project(project_root or os.path.dirname(os.path.abspath(out_dir)))
    if not project:
        log("constants: {} project not found, skipping".format(PROJECT_NAME))
        return None
    shell = os.path.join(project, "build", "wows-sandbox", "wows_shell")
    if not os.path.isfile(shell):
        log("constants: wows_shell missing at {}, skipping".format(shell))
        return None

    log("Generating constants.json (build {}) from {}".format(build, zip_path))
    tmp_out = out_path + ".tmp"
    cmd = [
        sys.executable,
        os.path.join(project, "build_constants.py"),
        "--scripts-zip", zip_path,
        "--shell", shell,
        "--output", tmp_out,
    ]
    try:
        proc = subprocess.run(cmd, cwd=project, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, errors="replace")
        output = (proc.stdout or "").strip()
        if output:
            log(output[-1500:])
        if proc.returncode != 0:
            raise RuntimeError("build_constants failed: exit {}".format(proc.returncode))
        with open(tmp_out, "r", encoding="utf-8") as f:
            json.load(f)
        os.replace(tmp_out, out_path)
    finally:
        if os.path.exists(tmp_out):
            os.remove(tmp_out)

    marker[mode_key] = dict(sig, updated_at=time.strftime("%Y-%m-%dT%H:%M:%S%z"))
    tmp_marker = marker_path + ".tmp"
    with open(tmp_marker, "w", encoding="utf-8") as f:
        json.dump(marker, f, indent=2)
    os.replace(tmp_marker, marker_path)
    log("constants.json generated: {} (build {})".format(out_path, build))
    return out_path
