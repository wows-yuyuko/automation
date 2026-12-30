"""Upload a local directory to a remote host over SSH/SFTP."""

import os
import posixpath
import time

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


def _upload_once(local_dir, host, remote_dir, user, port, key_file, password, log):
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

    remote_dir = posixpath.normpath(remote_dir)
    client.connect(**kwargs)
    try:
        sftp = client.open_sftp()
        _ensure_dir(sftp, remote_dir)
        count = 0
        for root, dirs, files in os.walk(local_dir):
            rel = os.path.relpath(root, local_dir)
            remote_root = remote_dir if rel == "." else posixpath.join(remote_dir, rel.replace(os.sep, "/"))
            _ensure_dir(sftp, remote_root)
            for name in sorted(files):
                if name.startswith(".wows_"):
                    continue
                sftp.put(os.path.join(root, name), posixpath.join(remote_root, name))
                count += 1
                if count % 1000 == 0:
                    log("  uploaded {} files...".format(count))
        sftp.close()
        log("Uploaded {} files to {}@{}:{}".format(count, user or "", host, remote_dir))
        return count
    finally:
        client.close()


def upload_dir(local_dir, host, remote_dir, user=None, port=22, key_file=None, password=None,
               retries=DEFAULT_RETRIES, retry_delay=RETRY_DELAY, log=print):
    """Recursively upload local_dir contents into remote_dir (overwrites existing files).

    retries: extra attempts after the first failure (default 3, so up to 4 attempts).
    """
    attempts = max(0, int(retries)) + 1
    last_error = None
    for attempt in range(1, attempts + 1):
        try:
            return _upload_once(local_dir, host, remote_dir, user, port, key_file, password, log)
        except Exception as e:
            last_error = e
            if attempt >= attempts:
                break
            log("Upload failed (attempt {}/{}): {}; retrying in {}s".format(attempt, attempts, e, retry_delay))
            if retry_delay and retry_delay > 0:
                time.sleep(retry_delay)
    raise last_error
