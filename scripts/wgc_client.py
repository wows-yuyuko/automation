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
import re
import shutil
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "vendor"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from wgc_download.api import (  # noqa: E402
    GC_PUBLISHER,
    LANG_CODE,
    META_PROTO,
    PATCHES_PROTO,
    USER_AGENT,
    build_direct_url,
    fetch_metadata,
    fetch_showroom,
    fetch_url,
    get_manifest,
)
from wgc_download.remote7z import RemoteFile, parse_archive_index  # noqa: E402
from patch_tools import apply_rdiff, apply_xdiff  # noqa: E402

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


def _is_model_pkg(filename):
    base = filename.rsplit("/", 1)[-1]
    return "vehicles" in base or base.startswith("camouflage_") or base.startswith("basecontent_")


def _select_client_entries(entries, packages, download_models=False):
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
    wanted += [e for e in files if e["filename"] == "bin/{}/res/scripts.zip".format(latest_bin)]
    if download_models:
        model_pkgs = [
            e for e in files
            if e["filename"].startswith("res_packages/") and e["filename"].endswith(".pkg")
            and _is_model_pkg(e["filename"])
        ]
        model_idx_names = {"bin/{}/idx/{}.idx".format(latest_bin, e["filename"].rsplit("/", 1)[-1][:-4].rsplit("_", 1)[0])
                           for e in model_pkgs}
        wanted += [e for e in idx_all if e["filename"] in model_idx_names]
        wanted += model_pkgs
    seen = set()
    deduped = []
    for e in wanted:
        if e["filename"] not in seen:
            seen.add(e["filename"])
            deduped.append(e)
    return latest_bin, deduped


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


_VERSION_SUFFIX_RE = re.compile(r"\.\d+(?:\.\d+){2,}$")


def _patch_target(filename):
    """Map a patch archive entry to (target path, kind); rdiff/xdiff carry a .<old-version> suffix."""
    for suffix, kind in ((".rdiff", "rdiff"), (".xdiff", "xdiff")):
        if filename.endswith(suffix):
            return _VERSION_SUFFIX_RE.sub("", filename[:-len(suffix)]), kind
    return filename, "full"


def _query_patch_chain(api_base, game_id, current_version):
    """Ask WGC what it would fetch to update from current_version; returns (statuses, steps in order)."""
    meta = fetch_metadata(api_base, game_id)
    metadata_version = (meta.findtext("version") or "").strip()
    chain_id = (meta.findtext("./predefined_section/chain_id") or "").strip()
    ct_elem = meta.find("./predefined_section/client_types")
    client_type = ct_elem.get("default") if ct_elem is not None else None
    if not metadata_version or not chain_id or not client_type:
        raise RuntimeError("metadata missing version/chain_id/client_type")
    part_ids = []
    for ct in ct_elem.findall("client_type"):
        if ct.get("id") == client_type:
            part_ids = [cp.get("id") for cp in ct.findall("client_parts/client_part")]
            break
    if not part_ids:
        raise RuntimeError("no client parts in metadata")
    params = {
        "game_id": game_id,
        "protocol_version": PATCHES_PROTO,
        "metadata_version": metadata_version,
        "metadata_protocol_version": META_PROTO,
        "client_type": client_type,
        "lang": LANG_CODE,
        "chain_id": chain_id,
        "game_installation": "false",
        "gc_publisher": GC_PUBLISHER,
    }
    for pid in part_ids:
        params[pid + "_current_version"] = current_version
    url = "{}/patches_chain/?{}".format(api_base, urllib.parse.urlencode(params))
    root = ET.fromstring(fetch_url(url))
    statuses = {}
    for part in root.findall("./parts_info/part"):
        statuses[part.findtext("name")] = part.findtext("status")
    chain_el = root.find("./patches_chain")
    steps = []
    if chain_el is not None:
        for patch in chain_el.findall("./patch"):
            torrents = [u.text.strip() for u in patch.findall("./torrent/urls/url") if u.text and u.text.strip()]
            torrent = torrents[0] if torrents else ""
            part = patch.findtext("part")
            vfrom = patch.findtext("version_from")
            vto = patch.findtext("version_to")
            for f in patch.findall("./files/file"):
                name = f.findtext("name")
                steps.append({
                    "part": part,
                    "version_from": vfrom,
                    "version_to": vto,
                    "name": name,
                    "size": int(f.findtext("size") or 0),
                    "unpacked_size": int(f.findtext("unpacked_size") or 0),
                    "download_url": build_direct_url(torrent, name),
                })
    return statuses, steps


def _collect_wanted(manifest, packages, download_models):
    """Entries unpack.py needs for the current version: (list of (entry, archive_url), latest_bin, expected)."""
    client_part = manifest["patches"].get("client")
    locale_part = manifest["patches"].get("locale")
    if not client_part or not client_part.get("files") or not client_part["files"][0].get("downloadUrl"):
        raise RuntimeError("no client download URL in manifest")
    client_url = client_part["files"][0]["downloadUrl"]
    entries = parse_archive_index(RemoteFile(client_url))
    latest_bin, selected = _select_client_entries(entries, packages, download_models=download_models)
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

    expected = {e["filename"]: e for e, _ in wanted}
    return wanted, latest_bin, expected


def _apply_incremental(dest, game, previous_version, version, expected, log=print):
    """Update <dest> from previous_version to version using WGC patch-chain .dspkg archives.

    Returns the list of rebuilt files; raises on anything unexpected so the caller can
    fall back to the full download. After patching every expected file must match the
    size published in the new full archive.
    """
    managed = ("client", "locale", "sdcontent")
    statuses, steps = _query_patch_chain(game["api_base"], game["app_id"], previous_version)
    by_part = {p: [] for p in managed}
    for st in steps:
        if st["part"] in by_part:
            by_part[st["part"]].append(st)
    for part in managed:
        seq = by_part[part]
        if not seq:
            raise RuntimeError("patch chain has no steps for part {}".format(part))
        prev_to = None
        for st in seq:
            if prev_to is None:
                if st["version_from"] not in (previous_version, "0"):
                    raise RuntimeError("unexpected patch base {} for {}".format(st["version_from"], part))
            elif st["version_from"] != prev_to:
                raise RuntimeError("broken patch chain for {}: expected from {}, got {}".format(
                    part, prev_to, st["version_from"]))
            prev_to = st["version_to"]
        if prev_to != version:
            raise RuntimeError("patch chain for {} ends at {}, expected {}".format(part, prev_to, version))

    rebuilt = []
    for st in steps:
        if st["part"] not in managed:
            continue
        url = st["download_url"]
        if not url:
            raise RuntimeError("patch step has no download URL: {}".format(st["name"]))
        log("  patch {} {} -> {} ({})".format(st["part"], st["version_from"], st["version_to"], st["name"]))
        patch_rf = RemoteFile(url)
        patch_entries = parse_archive_index(patch_rf)
        for e in patch_entries:
            if e["is_dir"]:
                continue
            target_rel, kind = _patch_target(e["filename"])
            if target_rel not in expected:
                continue
            target = os.path.join(dest, target_rel.replace("/", os.sep))
            os.makedirs(os.path.dirname(target), exist_ok=True)
            if kind == "full":
                if os.path.isfile(target) and os.path.getsize(target) == e["uncompressed_size"]:
                    continue
                log("    GET {}".format(target_rel))
                _extract_entry(url, e, target)
                rebuilt.append(target_rel)
            else:
                if not os.path.isfile(target):
                    raise RuntimeError("missing base file for patch: {}".format(target_rel))
                log("    {} {}".format(kind.upper(), target_rel))
                delta_tmp = target + ".patch.tmp"
                out_tmp = target + ".new.tmp"
                try:
                    _extract_entry(url, e, delta_tmp)
                    if kind == "rdiff":
                        apply_rdiff(target, delta_tmp, out_tmp)
                    else:
                        apply_xdiff(target, delta_tmp, out_tmp)
                    os.replace(out_tmp, target)
                finally:
                    for leftover in (delta_tmp, out_tmp):
                        if os.path.exists(leftover):
                            os.remove(leftover)
                rebuilt.append(target_rel)

    missing = []
    for rel, entry in expected.items():
        path = os.path.join(dest, rel.replace("/", os.sep))
        if not os.path.isfile(path):
            missing.append(rel)
        elif entry.get("uncompressed_size") and os.path.getsize(path) != entry["uncompressed_size"]:
            missing.append(rel)
    if missing:
        raise RuntimeError("{} file(s) missing or wrong size after patch (e.g. {})".format(
            len(missing), missing[0]))
    return rebuilt


def sync_client(game_id, dest, packages=None, force=False, download_models=False, incremental=True, log=print):
    """Make sure <dest> holds the client files needed for the current game version.

    Returns dict(version, previous, version_changed, extracted, removed, up_to_date, incremental).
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
    if (not force and previous == version and state.get("packages") == list(packages)
            and state.get("langs") == list(LANGS)
            and bool(state.get("download_models")) == bool(download_models)
            and any(p.endswith("/res/scripts.zip") for p in state.get("files", []))
            and state.get("files")):
        if all(os.path.isfile(os.path.join(dest, p.replace("/", os.sep))) for p in state["files"]):
            log("{} {} already up to date in {}".format(game_id, version, dest))
            return {"version": version, "previous": previous, "version_changed": False,
                    "extracted": [], "removed": [], "up_to_date": True, "incremental": False}

    os.makedirs(dest, exist_ok=True)
    wanted, latest_bin, expected = _collect_wanted(manifest, packages, download_models)

    extracted = []
    incremental_applied = False
    if incremental and not force and previous and previous != version and state.get("files"):
        try:
            extracted = _apply_incremental(dest, game, previous, version, expected, log=log)
            incremental_applied = True
            log("Incremental update applied: {} files rebuilt from {}, downloading only patch deltas".format(
                len(extracted), previous))
        except Exception as e:
            log("Incremental update unavailable ({}); falling back to full download".format(e))

    if not incremental_applied:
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

    keep = set(expected) | {"game_info.xml"}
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
        "download_models": bool(download_models),
        "files": sorted(keep),
        "incremental": bool(incremental_applied),
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    with open(state_path, "w", encoding="utf-8") as f:
        json.dump(new_state, f, indent=2)

    log("{} {} ready in {} ({} files {}, {} removed)".format(
        game_id, version, dest, len(extracted),
        "rebuilt via incremental patch" if incremental_applied else "extracted", len(removed)))
    return {
        "version": version,
        "previous": previous,
        "version_changed": previous != version,
        "extracted": extracted,
        "removed": removed,
        "up_to_date": False,
        "incremental": incremental_applied,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build a minimal WoWs client dir from WGC CDN")
    parser.add_argument("game", help="WGC application id, e.g. WOWS.WW.PRODUCTION")
    parser.add_argument("-d", "--dest", required=True, help="destination client directory")
    parser.add_argument("--packages", default=",".join(DEFAULT_PACKAGES),
                        help="comma separated pkg prefixes (default: %(default)s)")
    parser.add_argument("--download-models", action="store_true",
                        help="also download model packages needed by wows-exporter-3dmodel (vehicles/camouflage/basecontent)")
    parser.add_argument("--force", action="store_true", help="re-extract even if files exist")
    parser.add_argument("--no-incremental", action="store_true",
                        help="skip WGC patch-chain incremental update and download full entries")
    args = parser.parse_args()
    try:
        pkgs = [p.strip() for p in args.packages.split(",") if p.strip()]
        sync_client(args.game, args.dest, packages=pkgs, force=args.force,
                    download_models=args.download_models, incremental=not args.no_incremental)
    except Exception as e:
        print("Error: {}".format(e), file=sys.stderr)
        sys.exit(1)
