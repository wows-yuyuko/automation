"""Build a minimal WoWs client directory from WGC CDN using the vendored wgc-download.

Only the files wowsunpack / scripts/unpack.py actually read are downloaded:
  bin/<build>/idx/*.idx
  bin/<build>/res/texts/<lang>/LC_MESSAGES/global.mo
  res_packages/{system_data,gui,basecontent}_*.pkg
  game_info.xml  (synthesized for scripts/run.py and scripts/generate.py)

Usage:
  python wgc_client.py WOWS.WW.PRODUCTION -d <dest>
  python wgc_client.py WOWS.PT.PRODUCTION -d <dest> --packages system_data,gui
"""

import argparse
import json
import lzma
import os
import shutil
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "vendor"))

from wgc_download.api import USER_AGENT, fetch_showroom, get_manifest  # noqa: E402
from wgc_download.remote7z import RemoteFile, parse_archive_index  # noqa: E402

STATE_FILE = ".wgc_client.json"
# must match the languages read by generate.py (_read_supported_langs)
LANGS = ("en", "zh_sg")
# idx prefix -> res_packages/<prefix>_NNNN.pkg ; all four are needed for unpack.py parity
DEFAULT_PACKAGES = ("system_data", "gui", "basecontent", "spaces")


def _resolve_game(game_id):
    for g in fetch_showroom():
        if g["app_id"].upper() == game_id.upper():
            return g
    raise ValueError("unknown game id: {}".format(game_id))


def _select_client_entries(entries, packages):
    files = [e for e in entries if not e["is_dir"]]
    idx_all = [e for e in files if e["filename"].startswith("bin/") and "/idx/" in e["filename"] and e["filename"].endswith(".idx")]
    # the archive ships idx for every build dir; wowsunpack reads the highest numeric bin folder
    latest_bin = max(idx_all, key=lambda e: int(e["filename"].split("/")[1]))["filename"].split("/")[1]
    wanted = []
    # only idx matching the selected packages: a missing .pkg makes wowsunpack.exe hang on unknown index
    for pkg in packages:
        wanted += [e for e in idx_all if e["filename"] == "bin/{}/idx/{}.idx".format(latest_bin, pkg)]
    for pkg in packages:
        wanted += [e for e in files if e["filename"].startswith("res_packages/{}_".format(pkg)) and e["filename"].endswith(".pkg")]
    return latest_bin, wanted


def _select_locale_entries(entries, langs, latest_bin):
    return [
        e for e in entries
        if not e["is_dir"]
        and e["filename"].startswith("bin/{}/res/texts/".format(latest_bin))
        and e["filename"].endswith("/LC_MESSAGES/global.mo")
        and e["filename"].split("/res/texts/")[1].split("/")[0] in langs
    ]


def _select_space_entries(entries, latest_bin):
    """Everything in the sdcontent part: map idx files + res_packages/*.pkg (spaces_*, e15_*, future map pkgs)."""
    files = [e for e in entries if not e["is_dir"]]
    idx = [
        e for e in files
        if e["filename"].startswith("bin/{}/idx/".format(latest_bin))
        and e["filename"].endswith(".idx")
    ]
    pkgs = [
        e for e in files
        if e["filename"].startswith("res_packages/") and e["filename"].endswith(".pkg")
    ]
    return idx + pkgs


def _extract_entry(archive_url, entry, dest_path, retries=3, log=print):
    """Stream one entry from the remote .dspkg to dest_path (range request + local decompress).

    CDN connections can close early mid-body without an exception, so verify both the
    compressed byte count and decompressed size, and retry the whole range on mismatch.
    """
    tmp = dest_path + ".part"
    filters = entry.get("filters") or []
    expected_csize = entry.get("compressed_size") or 0
    expected_size = entry.get("uncompressed_size") or 0
    attempts = max(0, int(retries)) + 1
    last_error = None
    for attempt in range(1, attempts + 1):
        dec = lzma.LZMADecompressor(format=lzma.FORMAT_RAW, filters=filters) if filters else None
        received = 0
        written = 0
        try:
            req = urllib.request.Request(archive_url, headers={
                "User-Agent": USER_AGENT,
                "Range": "bytes={}-{}".format(entry["offset"], entry["offset"] + entry["compressed_size"] - 1),
            })
            with urllib.request.urlopen(req, timeout=300) as resp, open(tmp, "wb") as fp:
                while True:
                    chunk = resp.read(1024 * 1024)
                    if not chunk:
                        break
                    received += len(chunk)
                    data = dec.decompress(chunk) if dec is not None else chunk
                    if data:
                        fp.write(data)
                        written += len(data)
            if expected_csize and received != expected_csize:
                raise RuntimeError("truncated download for {}: got {}/{} compressed bytes".format(
                    entry["filename"], received, expected_csize))
            if expected_size and written != expected_size:
                raise RuntimeError("size mismatch for {}: got {}, expected {}".format(
                    entry["filename"], written, expected_size))
            os.replace(tmp, dest_path)
            return
        except Exception as e:
            last_error = e
            if os.path.exists(tmp):
                os.remove(tmp)
            if attempt < attempts:
                log("  retry {}/{} for {}: {}".format(attempt, attempts - 1, entry["filename"], e))
                time.sleep(3)
    raise last_error


def _write_game_info(dest, game_id, version):
    content = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        "<game_info>\n"
        "    <id>{}</id>\n"
        '    <version name="client" available="{}" installed="{}" />\n'
        "</game_info>\n"
    ).format(game_id, version, version)
    with open(os.path.join(dest, "game_info.xml"), "w", encoding="utf-8") as f:
        f.write(content)


def _prune_empty_dirs(dest, rel_path):
    d = os.path.dirname(os.path.join(dest, rel_path.replace("/", os.sep)))
    dest_abs = os.path.abspath(dest)
    while os.path.abspath(d) != dest_abs and os.path.isdir(d) and not os.listdir(d):
        os.rmdir(d)
        d = os.path.dirname(d)


def sync_client(game_id, dest, packages=None, force=False, log=print):
    """Make sure <dest> holds the client files needed for the current game version.

    Returns dict(version, previous, version_changed, extracted, removed, up_to_date).
    """
    packages = tuple(packages or DEFAULT_PACKAGES)
    dest = os.path.abspath(dest)
    state_path = os.path.join(dest, STATE_FILE)

    game = _resolve_game(game_id)
    manifest = get_manifest(game["api_base"], game["app_id"])
    version = manifest["latestVersion"]

    state = {}
    if os.path.isfile(state_path):
        try:
            with open(state_path, "r", encoding="utf-8") as f:
                state = json.load(f)
        except Exception:
            state = {}

    previous = state.get("version")
    if not force and previous == version and state.get("packages") == list(packages) and state.get("langs") == list(LANGS) and state.get("files"):
        if all(os.path.isfile(os.path.join(dest, p.replace("/", os.sep))) for p in state["files"]):
            log("{} {} already up to date in {}".format(game_id, version, dest))
            return {"version": version, "previous": previous, "version_changed": False, "extracted": [], "removed": [], "up_to_date": True}

    client_part = manifest["patches"].get("client")
    locale_part = manifest["patches"].get("locale")
    if not client_part or not client_part.get("files") or not client_part["files"][0].get("downloadUrl"):
        raise RuntimeError("no client download URL in manifest")

    os.makedirs(dest, exist_ok=True)

    client_url = client_part["files"][0]["downloadUrl"]
    entries = parse_archive_index(RemoteFile(client_url))
    latest_bin, selected = _select_client_entries(entries, packages)
    if not selected:
        raise RuntimeError("no matching client entries found (packages: {})".format(",".join(packages)))
    wanted = [(e, client_url) for e in selected]

    if locale_part and locale_part.get("files") and locale_part["files"][0].get("downloadUrl"):
        locale_url = locale_part["files"][0]["downloadUrl"]
        locale_entries = parse_archive_index(RemoteFile(locale_url))
        wanted += [(e, locale_url) for e in _select_locale_entries(locale_entries, LANGS, latest_bin)]

    if "spaces" in packages:
        sd_part = manifest["patches"].get("sdcontent")
        if not sd_part or not sd_part.get("files") or not sd_part["files"][0].get("downloadUrl"):
            raise RuntimeError("no sdcontent download URL in manifest")
        sd_url = sd_part["files"][0]["downloadUrl"]
        sd_entries = parse_archive_index(RemoteFile(sd_url))
        wanted += [(e, sd_url) for e in _select_space_entries(sd_entries, latest_bin)]

    extracted = []
    for e, archive_url in wanted:
        target = os.path.join(dest, e["filename"].replace("/", os.sep))
        if not force and os.path.isfile(target) and os.path.getsize(target) == e["uncompressed_size"]:
            continue
        log("  GET {} ({})".format(e["filename"], e["uncompressed_size"]))
        os.makedirs(os.path.dirname(target), exist_ok=True)
        _extract_entry(archive_url, e, target)
        extracted.append(e["filename"])

    _write_game_info(dest, game["app_id"], version)

    keep = {e["filename"] for e, _ in wanted} | {"game_info.xml"}
    removed = []
    for old in state.get("files", []):
        if old not in keep:
            p = os.path.join(dest, old.replace("/", os.sep))
            if os.path.isfile(p):
                os.remove(p)
                removed.append(old)
                _prune_empty_dirs(dest, old)

    new_state = {
        "game_id": game["app_id"],
        "version": version,
        "bin": latest_bin,
        "packages": list(packages),
        "langs": list(LANGS),
        "files": sorted(keep),
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    with open(state_path, "w", encoding="utf-8") as f:
        json.dump(new_state, f, indent=2)

    log("{} {} ready in {} ({} files extracted, {} removed)".format(game_id, version, dest, len(extracted), len(removed)))
    return {
        "version": version,
        "previous": previous,
        "version_changed": previous != version,
        "extracted": extracted,
        "removed": removed,
        "up_to_date": False,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build a minimal WoWs client dir from WGC CDN")
    parser.add_argument("game", help="WGC application id, e.g. WOWS.WW.PRODUCTION")
    parser.add_argument("-d", "--dest", required=True, help="destination client directory")
    parser.add_argument("--packages", default=",".join(DEFAULT_PACKAGES),
                        help="comma separated pkg prefixes (default: %(default)s)")
    parser.add_argument("--force", action="store_true", help="re-extract even if files exist")
    args = parser.parse_args()
    try:
        pkgs = [p.strip() for p in args.packages.split(",") if p.strip()]
        sync_client(args.game, args.dest, packages=pkgs, force=args.force)
    except Exception as e:
        print("Error: {}".format(e), file=sys.stderr)
        sys.exit(1)
