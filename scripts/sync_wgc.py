"""Sync the vendored wgc-download package from its upstream git repo.

Usage:
  python sync_wgc.py                  # pull latest from upstream (GitHub) into vendor/wgc_download
  python sync_wgc.py --check         # only report whether upstream has a newer commit
  python sync_wgc.py --source <path> # use a local clone of wgc-download as the upstream source
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VENDOR_DIR = Path(ROOT) / "vendor" / "wgc_download"
META_FILE = VENDOR_DIR / "UPSTREAM.json"
DEFAULT_REPO = "https://github.com/Monstrofil/wgc-download.git"
PACKAGE_SUBDIR = "src/wgc_download"
TMP_DIR = Path(ROOT) / ".tmp" / "wgc_sync"


def _git(args, cwd=None):
    p = subprocess.run(
        ["git"] + args,
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if p.returncode != 0:
        raise RuntimeError("git {} failed: {}".format(" ".join(args), p.stderr.strip() or p.stdout.strip()))
    return p.stdout.strip()


def _read_meta():
    if META_FILE.exists():
        try:
            return json.loads(META_FILE.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def _is_local_repo(source):
    p = Path(source)
    return p.is_dir() and (p / ".git").exists()


def _head_of(source, is_local):
    if is_local:
        commit = _git(["-C", str(source), "rev-parse", "HEAD"])
        date = _git(["-C", str(source), "log", "-1", "--format=%cI", "HEAD"])
        return commit, date
    out = _git(["ls-remote", source, "HEAD"])
    if not out:
        raise RuntimeError("could not resolve HEAD of {}".format(source))
    return out.split()[0], None


def _clone(source, is_local):
    _cleanup()
    TMP_DIR.parent.mkdir(parents=True, exist_ok=True)
    args = ["clone", "--quiet"]
    if not is_local:
        args += ["--depth", "1"]
    args += [str(source), str(TMP_DIR)]
    _git(args)
    commit = _git(["-C", str(TMP_DIR), "rev-parse", "HEAD"])
    date = _git(["-C", str(TMP_DIR), "log", "-1", "--format=%cI", "HEAD"])
    return TMP_DIR, commit, date


def _cleanup():
    if TMP_DIR.exists():
        shutil.rmtree(TMP_DIR)


def _install_vendor(cloned_root):
    src = cloned_root / PACKAGE_SUBDIR
    if not src.is_dir():
        raise RuntimeError("{} not found in upstream checkout".format(PACKAGE_SUBDIR))

    VENDOR_DIR.mkdir(parents=True, exist_ok=True)
    new_files = set()
    for item in src.rglob("*"):
        if item.is_dir():
            continue
        rel = item.relative_to(src)
        # only vendor python package files; upstream repo metadata (README/LICENSE) is not needed
        if item.suffix not in (".py",):
            continue
        target = VENDOR_DIR / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item, target)
        new_files.add(rel)

    # drop files that disappeared upstream
    for item in list(VENDOR_DIR.rglob("*")):
        if item.is_file() and item != META_FILE:
            rel = item.relative_to(VENDOR_DIR)
            if rel not in new_files:
                item.unlink()
    return sorted(str(f) for f in new_files)


def sync(source=None, check=False, force=False, log=print):
    meta = _read_meta()
    upstream = source or meta.get("repo") or DEFAULT_REPO
    is_local = _is_local_repo(upstream)

    head, date = _head_of(upstream, is_local)
    old = meta.get("commit")

    if head == old and not force:
        log("wgc-download is up to date with upstream ({}: {})".format(upstream, head[:10]))
        return {"changed": False, "commit": head, "previous": old}

    if check:
        log("upstream has a new commit: {} -> {}".format((old or "")[:10], head[:10]))
        return {"changed": True, "commit": head, "previous": old, "check_only": True}

    cloned, clone_commit, clone_date = _clone(upstream, is_local)
    try:
        if clone_commit != head:
            head, date = clone_commit, clone_date
        files = _install_vendor(cloned)
        repo = upstream if not is_local else meta.get("repo") or DEFAULT_REPO
        meta = {
            "repo": repo,
            "commit": head,
            "commit_date": date,
            "synced_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "files": files,
        }
        META_FILE.write_text(json.dumps(meta, indent=2), encoding="utf-8")
        log("synced wgc-download {} ({} files) from {}".format(head[:10], len(files), upstream))
        return {"changed": True, "commit": head, "previous": old, "files": files}
    finally:
        _cleanup()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Sync vendored wgc-download from upstream")
    parser.add_argument("--source", help="git URL or local clone path (default: upstream repo)")
    parser.add_argument("--check", action="store_true", help="only check, do not modify vendor/")
    parser.add_argument("--force", action="store_true", help="re-sync even if commit is unchanged")
    args = parser.parse_args()
    try:
        sync(source=args.source, check=args.check, force=args.force)
    except Exception as e:
        print("Error: {}".format(e), file=sys.stderr)
        sys.exit(1)
