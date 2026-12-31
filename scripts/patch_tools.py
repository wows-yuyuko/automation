"""Apply WGC incremental patch entries: librsync .rdiff (pure Python) and xdelta3 .xdiff."""

import os
import shutil
import subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_RDIFF_MAGIC = b"rs\x026"
_WIDTHS = (1, 2, 4, 8)
_CHUNK = 4 * 1024 * 1024


def _copy_stream(src, dst, n):
    remaining = n
    while remaining > 0:
        chunk = src.read(min(_CHUNK, remaining))
        if not chunk:
            raise ValueError("unexpected EOF in rdiff stream")
        dst.write(chunk)
        remaining -= len(chunk)


def apply_rdiff(base_path, delta_path, out_path):
    """Apply a librsync delta (magic 0x72730236) to base_path, writing out_path."""
    with open(base_path, "rb") as base, open(delta_path, "rb") as delta, open(out_path, "wb") as out:
        if delta.read(4) != _RDIFF_MAGIC:
            raise ValueError("not a librsync delta: {}".format(delta_path))
        while True:
            op_byte = delta.read(1)
            if not op_byte:
                raise ValueError("unexpected EOF in rdiff header")
            op = op_byte[0]
            if op == 0:
                break
            if 1 <= op <= 64:
                _copy_stream(delta, out, op)
            elif 0x41 <= op <= 0x44:
                width = _WIDTHS[op - 0x41]
                length = int.from_bytes(delta.read(width), "big")
                _copy_stream(delta, out, length)
            elif 0x45 <= op <= 0x54:
                idx = op - 0x45
                w_pos = _WIDTHS[idx // 4]
                w_len = _WIDTHS[idx % 4]
                pos = int.from_bytes(delta.read(w_pos), "big")
                length = int.from_bytes(delta.read(w_len), "big")
                base.seek(pos)
                _copy_stream(base, out, length)
            else:
                raise ValueError("unsupported rdiff opcode 0x{:02x}".format(op))


def find_xdelta3():
    env = os.environ.get("XDELTA3_BIN")
    if env and os.path.isfile(env):
        return env
    name = "xdelta3.exe" if os.name == "nt" else "xdelta3"
    for plat in (("win64", "linux64") if os.name == "nt" else ("linux64", "win64")):
        cand = os.path.join(ROOT, "vendor", "bin", plat, name)
        if os.path.isfile(cand):
            return cand
    found = shutil.which("xdelta3")
    if found:
        return found
    raise FileNotFoundError("xdelta3 not found (set XDELTA3_BIN or install xdelta3)")


def apply_xdiff(base_path, delta_path, out_path):
    """Decode an xdelta3/VCDIFF patch against base_path into out_path."""
    exe = find_xdelta3()
    proc = subprocess.run([exe, "-d", "-f", "-s", base_path, delta_path, out_path],
                          capture_output=True)
    if proc.returncode != 0:
        raise RuntimeError("xdelta3 failed ({}): {}".format(
            proc.returncode, proc.stderr.decode("utf-8", "replace").strip()[-300:]))
