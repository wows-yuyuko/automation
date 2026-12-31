"""Run the shipdata compiler jar to build ship info output."""

import glob
import os
import shutil
import subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JAR_NAME = "wows-replay-wg-shipdata-1.0.0-SNAPSHOT.jar"
MAIN_CLASS = "com.shinoaki.wowsreplay.shipdata.cli.ShipDataCli"
LIB_DIR = os.path.join(ROOT, "lib")


def _java_executable():
    explicit = os.environ.get("JAVA_BIN")
    if explicit:
        return explicit
    java_home = os.environ.get("JAVA_HOME")
    if java_home:
        cand = os.path.join(java_home, "bin", "java.exe" if os.name == "nt" else "java")
        if os.path.isfile(cand):
            return cand
    found = shutil.which("java")
    if found:
        return found
    raise RuntimeError("java executable not found (set JAVA_BIN or JAVA_HOME)")


def classpath():
    jar = os.path.join(ROOT, JAR_NAME)
    if not os.path.isfile(jar):
        raise FileNotFoundError("shipdata jar not found: {}".format(jar))
    items = [jar]
    if os.path.isdir(LIB_DIR):
        items.extend(sorted(glob.glob(os.path.join(LIB_DIR, "*.jar"))))
    return os.pathsep.join(items)


def run_shipdata(input_path, out_dir, version=None, java_bin=None, log=print):
    """Compile GameParams.data with ShipDataCli into out_dir."""
    input_path = os.path.abspath(input_path)
    out_dir = os.path.abspath(out_dir)
    if not os.path.isfile(input_path):
        raise FileNotFoundError("GameParams.data not found: {}".format(input_path))
    os.makedirs(out_dir, exist_ok=True)

    cmd = [
        java_bin or _java_executable(),
        "-Xmx2g",
        "-Dstdout.encoding=UTF-8",
        "-Dstderr.encoding=UTF-8",
        "-cp", classpath(),
        MAIN_CLASS,
        "--input", input_path,
        "--out", out_dir,
    ]
    if version:
        cmd.extend(["--version", str(version)])
    log("Running shipdata: {}".format(out_dir))
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       text=True, encoding="utf-8", errors="replace")
    if p.stdout.strip():
        log(p.stdout.rstrip())
    if p.stderr.strip():
        log(p.stderr.rstrip())
    if p.returncode != 0:
        raise RuntimeError("shipdata failed (exit {})".format(p.returncode))
    return out_dir
