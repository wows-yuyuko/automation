"""Upload local directories to a remote host over SSH/SFTP with hash-based incremental upload.

Directories are packed into a zip locally, transferred as one SFTP file, and extracted remotely
with unzip; single files are still sent directly.
"""

import hashlib
import json
import os
import posixpath
import shlex
import time
import uuid
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP_DIR = os.path.join(ROOT, ".tmp")

DEFAULT_RETRIES = 3
RETRY_DELAY = 5


def _ensure_dir(sftp, remote_dir):
    path = "/" if remote_dir.startswith("/") else ""
    for part in remote_dir.split("/"):
        if not part:
            continue
        path = posixpath.join(path, part) if path else part
        try:
            sftp.stat(path)
        except IOError:
            sftp.mkdir(path)


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


_INTERNAL_MARKERS = (".wows_upload.json", ".wows_constants.json")


def _collect_files(local_dir, skip_names):
    files = []
    for root, dirs, names in os.walk(local_dir):
        dirs.sort()
        for name in sorted(names):
            if name in _INTERNAL_MARKERS or name in skip_names:
                continue
            full = os.path.join(root, name)
            rel = os.path.relpath(full, local_dir).replace(os.sep, "/")
            files.append((rel, full, _sha256(full)))
    return files


def _target_meta(host, port, remote_dir, user):
    return {
        "host": host,
        "port": int(port),
        "user": user or "",
        "remote": posixpath.normpath(remote_dir),
    }


def _load_state(state_file, target):
    if not state_file or not os.path.isfile(state_file):
        return None
    try:
        with open(state_file, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return None
    if data.get("target") != target or not isinstance(data.get("files"), dict):
        return None
    return data["files"]


def _save_state(state_file, target, files):
    os.makedirs(os.path.dirname(os.path.abspath(state_file)), exist_ok=True)
    payload = {
        "target": target,
        "files": {rel: sha for rel, _, sha in files},
    }
    tmp = state_file + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    os.replace(tmp, state_file)


def _connect(host, port, user, key_file, password):
    import paramiko

    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    kwargs = {"hostname": host, "port": port, "username": user}
    if key_file:
        kwargs["key_filename"] = os.path.expanduser(key_file)
        kwargs["allow_agent"] = False
        kwargs["look_for_keys"] = False
    elif password:
        kwargs["password"] = password
        kwargs["allow_agent"] = False
        kwargs["look_for_keys"] = False
    client.connect(**kwargs)
    return client


def _make_zip(files):
    os.makedirs(TMP_DIR, exist_ok=True)
    zip_path = os.path.join(TMP_DIR, "wows_upload_{}.zip".format(uuid.uuid4().hex))
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_STORED, allowZip64=True) as zf:
        for rel, full, _ in files:
            zf.write(full, arcname=rel)
    return zip_path


def _extract_remote(client, remote_zip, remote_dir):
    cmd = ("mkdir -p {d} && unzip -o -q {z} -d {d}; rc=$?; rm -f {z}; exit $rc").format(
        d=shlex.quote(remote_dir), z=shlex.quote(remote_zip))
    _, stdout, stderr = client.exec_command(cmd)
    rc = stdout.channel.recv_exit_status()
    if rc != 0:
        err = stderr.read().decode("utf-8", "replace").strip()
        raise RuntimeError("remote unzip failed (exit {}): {}".format(rc, err))


def _upload_zip(files, host, remote_dir, user, port, key_file, password, log):
    remote_dir = posixpath.normpath(remote_dir)
    remote_zip = "/tmp/wows_upload_{}.zip".format(uuid.uuid4().hex)
    zip_path = _make_zip(files)
    try:
        size = os.path.getsize(zip_path)
        client = _connect(host, port, user, key_file, password)
        try:
            sftp = client.open_sftp()
            _ensure_dir(sftp, remote_dir)
            sftp.put(zip_path, remote_zip)
            sftp.close()
            _extract_remote(client, remote_zip, remote_dir)
        finally:
            client.close()
        log("Uploaded {} files as zip ({:.1f} MB) to {}@{}:{}".format(
            len(files), size / 1048576.0, user or "", host, remote_dir))
        return len(files)
    finally:
        try:
            os.remove(zip_path)
        except OSError:
            pass


def upload_dir(local_dir, host, remote_dir, user=None, port=22, key_file=None, password=None,
               retries=DEFAULT_RETRIES, retry_delay=RETRY_DELAY, skip_names=(), state_file=None, log=print):
    """Recursively upload local_dir contents into remote_dir (overwrites existing files).

    retries: extra attempts after the first failure (default 3, so up to 4 attempts).
    skip_names: file names (top-level or in subdirs) to exclude from upload.
    state_file: JSON hash cache; when given, only new/changed files are uploaded.
    """
    skip_names = frozenset(skip_names or ())
    target = _target_meta(host, port, remote_dir, user)
    files = _collect_files(local_dir, skip_names)
    previous = _load_state(state_file, target) if state_file else None
    if previous is not None:
        to_upload = [f for f in files if previous.get(f[0]) != f[2]]
    else:
        to_upload = files

    if not to_upload:
        log("No changed files to upload ({} files tracked)".format(len(files)))
        if state_file:
            _save_state(state_file, target, files)
        return 0

    attempts = max(0, int(retries)) + 1
    last_error = None
    for attempt in range(1, attempts + 1):
        try:
            count = _upload_zip(to_upload, host, remote_dir, user, port, key_file, password, log)
            if state_file:
                _save_state(state_file, target, files)
            return count
        except Exception as e:
            last_error = e
            if attempt >= attempts:
                break
            log("Upload failed (attempt {}/{}): {}; retrying in {}s".format(attempt, attempts, e, retry_delay))
            if retry_delay and retry_delay > 0:
                time.sleep(retry_delay)
    raise last_error


def _resolve_file_target(remote_path, local_file):
    norm = posixpath.normpath(remote_path)
    if norm.endswith(".json"):
        return posixpath.dirname(norm), posixpath.basename(norm)
    return norm, os.path.basename(local_file)


def _upload_single(local_file, host, remote_dir, remote_name, user, port, key_file, password):
    client = _connect(host, port, user, key_file, password)
    try:
        sftp = client.open_sftp()
        _ensure_dir(sftp, remote_dir)
        sftp.put(local_file, posixpath.join(remote_dir, remote_name))
        sftp.close()
    finally:
        client.close()


def upload_file(local_file, host, remote_path, user=None, port=22, key_file=None, password=None,
                retries=DEFAULT_RETRIES, retry_delay=RETRY_DELAY, state_file=None, log=print):
    """Upload one file to remote_path.

    remote_path ending with .json is the destination file path; otherwise it is treated as
    a directory and the local file name is kept. Hash-cached via state_file.
    """
    local_file = os.path.abspath(local_file)
    name = os.path.basename(local_file)
    remote_dir, remote_name = _resolve_file_target(remote_path, local_file)
    remote_full = posixpath.join(remote_dir, remote_name)
    target = _target_meta(host, port, remote_full, user)
    files = [(name, local_file, _sha256(local_file))]
    previous = _load_state(state_file, target) if state_file else None
    if previous is not None and previous.get(name) == files[0][2]:
        log("No changes to upload for {}".format(remote_full))
        return 0

    attempts = max(0, int(retries)) + 1
    last_error = None
    for attempt in range(1, attempts + 1):
        try:
            _upload_single(local_file, host, remote_dir, remote_name, user, port, key_file, password)
            if state_file:
                _save_state(state_file, target, files)
            log("Uploaded {} to {}@{}:{}".format(name, user or "", host, remote_full))
            return 1
        except Exception as e:
            last_error = e
            if attempt >= attempts:
                break
            log("Upload failed (attempt {}/{}): {}; retrying in {}s".format(attempt, attempts, e, retry_delay))
            if retry_delay and retry_delay > 0:
                time.sleep(retry_delay)
    raise last_error
