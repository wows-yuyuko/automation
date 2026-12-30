"""Build the wowsunpack CLI from wows-toolkit (Rust) and install it into vendor/wowsunpack/."""

import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TARGET_DIR = os.path.join(ROOT, ".cargo-target")
BIN_NAME = "wowsunpack.exe" if os.name == "nt" else "wowsunpack"
BIN_DIR = os.path.join(ROOT, "vendor", "wowsunpack")
BIN_PATH = os.path.join(BIN_DIR, BIN_NAME)


def find_toolkit():
    candidates = []
    if os.environ.get("WOWS_TOOLKIT_DIR"):
        candidates.append(os.environ["WOWS_TOOLKIT_DIR"])
    candidates.append(os.path.join(os.path.dirname(ROOT), "wows-toolkit"))
    candidates.append(os.path.join(ROOT, "wows-toolkit"))
    for c in candidates:
        if c and os.path.isfile(os.path.join(c, "Cargo.toml")):
            return os.path.abspath(c)
    raise RuntimeError(
        "wows-toolkit source not found (set WOWS_TOOLKIT_DIR or place wows-toolkit next to automation/)"
    )


def build(force=False, log=print):
    if os.path.isfile(BIN_PATH) and not force:
        return BIN_PATH
    toolkit = find_toolkit()
    log("Building wowsunpack from {} ...".format(toolkit))
    env = dict(os.environ, CARGO_TARGET_DIR=TARGET_DIR)
    subprocess.run(
        ["cargo", "build", "--release", "-p", "wowsunpack", "--bin", "wowsunpack"],
        cwd=toolkit, env=env, check=True,
    )
    built = os.path.join(TARGET_DIR, "release", BIN_NAME)
    if not os.path.isfile(built):
        raise RuntimeError("build finished but binary not found: {}".format(built))
    os.makedirs(BIN_DIR, exist_ok=True)
    shutil.copy2(built, BIN_PATH)
    if os.name != "nt":
        os.chmod(BIN_PATH, 0o755)
    log("wowsunpack installed to {}".format(BIN_PATH))
    return BIN_PATH


def ensure(log=print):
    override = os.environ.get("WOWSUNPACK_BIN")
    if override:
        if not os.path.isfile(override):
            raise RuntimeError("WOWSUNPACK_BIN not found: {}".format(override))
        return override
    if os.path.isfile(BIN_PATH):
        return BIN_PATH
    return build(log=log)


if __name__ == "__main__":
    build(force="--force" in sys.argv)
