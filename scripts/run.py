import argparse
import getpass
import json
import os
import posixpath
import shutil
import subprocess
import sys
import time
import traceback

from wgc_client import sync_client

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.dirname(os.path.abspath(__file__))
LIVE_GAME = "WOWS.WW.PRODUCTION"
PT_GAME = "WOWS.PT.PRODUCTION"
# (config flag, game id, output subdir, client subdir)
MODE_SPECS = (
    ('live', LIVE_GAME, 'live', 'live'),
    ('pt', PT_GAME, 'public_test', 'pt'),
)
SPACE_FILES = ['space.settings', 'minimap.png', 'minimap_water.png', 'screen.png', 'underwater.png', 'macro.png']
BUILD_MARKER = '.wows_build.json'
UPLOAD_MARKER = '.wows_upload.json'
REQUIRED_OUTPUT_DIRS = ('assets', 'battle_hud', 'minimap-type', 'ribbons', 'ship-silhouettes',
                        'spaces_map', 'lang', 'scripts', 'constants')


def log(message):
    """
    log message to ../logs with today's date as the name, append to existing logs
    """
    log_path = os.path.join(ROOT, "logs")
    if not os.path.exists(log_path):
        os.makedirs(log_path)
    today = time.strftime("%Y-%m-%d")
    log_file = os.path.join(log_path, today + ".log")
    # time string with milliseconds
    time_str = time.strftime("%H:%M:%S") + ".{:03d}".format(int(time.time() * 100000) % 100000)
    with open(log_file, "a", encoding="utf-8") as f:
        f.write("{}==={}\n".format(time_str, message))
    print(message)


def run_command(command):
    """Run a command and return the output"""
    p = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, shell=True)
    output, error = p.communicate()
    output = output.decode("utf-8", errors='ignore').replace("\r\n", "\n")
    error = error.decode("utf-8", errors='ignore').replace("\r\n", "\n")
    log(output)
    log(error)

    # check if output contains 'error', 'fatal', 'exception' or similar
    for out in [output, error]:
        if any(x in out.lower() for x in ["error", "fatal", "exception"]):
            log("Error in command: {}".format(command))
            raise Exception("Error in command: {}".format(command))
    if p.returncode != 0:
        log("Error in command: {}".format(command))
        raise Exception("Error in command: {}".format(command))


def move(src: str, dest: str) -> None:
    """
    Move from src to dest, if dest exists, delete it first
    """
    log("Moving {} to {}".format(src, dest))
    if os.path.exists(dest):
        log("Deleting {}".format(dest))
        if os.path.isfile(dest):
            os.remove(dest)
        else:
            shutil.rmtree(dest)
    folder_path = os.path.dirname(dest)
    if not os.path.exists(folder_path):
        log("Creating {}".format(folder_path))
        os.makedirs(folder_path)
    shutil.move(src, dest)


def copy_filtered(src: str, dest: str, keep: list) -> None:
    """
    Copy src to dest, keeping only files whose name is in keep list
    """
    log("Copying {} to {} filtered by {}".format(src, dest, keep))
    if not os.path.exists(dest):
        os.makedirs(dest)

    for root, dirs, files in os.walk(src):
        rel = os.path.relpath(root, src)
        dest_root = os.path.join(dest, rel) if rel != '.' else dest
        for f in files:
            if f in keep:
                d = os.path.join(dest_root, f)
                os.makedirs(os.path.dirname(d), exist_ok=True)
                shutil.copy2(os.path.join(root, f), d)


def build_output(client_path: str, out_dir: str, output_gameparams: bool = False) -> None:
    log("Building data from {} into {}".format(client_path, out_dir))

    python_path = '"{}"'.format(sys.executable)
    run_command(python_path + ' clean.py')
    run_command(python_path + ' unpack.py ' + client_path)
    run_command(python_path + ' generate.py ' + client_path)
    run_command(python_path + ' additional.py --all')

    if os.path.exists(out_dir):
        log("Cleaning {}".format(out_dir))
        shutil.rmtree(out_dir)
    os.makedirs(out_dir)

    # static asset dirs + per-language files
    for name in ('assets', 'battle_hud', 'minimap-type', 'ribbons', 'ship-silhouettes', 'lang'):
        move('./' + name, os.path.join(out_dir, name))

    if output_gameparams:
        move('./content/GameParams.data', os.path.join(out_dir, 'GameParams.data'))
    else:
        log("Skip GameParams.data output (output_gameparams=false)")
    copy_filtered('spaces', os.path.join(out_dir, 'spaces_map'), SPACE_FILES)
    move('./scripts', os.path.join(out_dir, 'scripts'))
    move('./gui/data/constants', os.path.join(out_dir, 'constants'))


def _read_json(path):
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return None


def _write_json(path, data):
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=2)


def _output_is_current(out_dir, version, output_gameparams):
    if not os.path.isdir(out_dir):
        return False
    marker = _read_json(os.path.join(out_dir, BUILD_MARKER))
    if not marker or marker.get('version') != version:
        return False
    if bool(marker.get('output_gameparams')) != bool(output_gameparams):
        return False
    if not all(os.path.isdir(os.path.join(out_dir, d)) for d in REQUIRED_OUTPUT_DIRS):
        return False
    if output_gameparams and not os.path.isfile(os.path.join(out_dir, 'GameParams.data')):
        return False
    return True


def _upload_is_current(out_dir, version, ssh_host, ssh_port, ssh_user, ssh_remote):
    marker = _read_json(os.path.join(out_dir, UPLOAD_MARKER))
    if not marker:
        return False
    return (
        marker.get('version') == version
        and marker.get('host') == ssh_host
        and int(marker.get('port', 0)) == ssh_port
        and marker.get('user') == ssh_user
        and marker.get('remote') == ssh_remote
    )


DEFAULT_CONFIG = {
    'out': 'out',
    'live': True,
    'pt': False,
    'client': '',
    'no_sync': False,
    'output_gameparams': False,
    'upload': False,
    'upload_live': True,
    'upload_pt': True,
    'ssh_host': '',
    'ssh_port': 22,
    'ssh_retries': 3,
    'ssh_user': '',
    'ssh_key': '',
    'ssh_password': '',
    'ssh_remote': '',
}


def load_config(path):
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except Exception as e:
        raise SystemExit('Invalid config {}: {}'.format(path, e))
    if not isinstance(data, dict):
        raise SystemExit('Invalid config {}: expected a JSON object'.format(path))
    return data


def _pick(cli_value, cfg, key, default):
    """CLI argument wins over config.json, which wins over the built-in default."""
    if cli_value is not None:
        return cli_value
    value = cfg.get(key, default)
    return default if value is None else value


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description="Unpack WoWs client (skeleton) and build data output")
    parser.add_argument('--config', default=os.path.join(ROOT, 'config.json'),
                        help='JSON config file (default: <repo>/config.json)')
    parser.add_argument('--out', default=None,
                        help='output root directory; live goes to <out>/live, PT to <out>/public_test '
                             '(default: config out or <repo>/out)')
    parser.add_argument('--live', dest='live', action='store_true', default=None,
                        help='run live server data (enabled by default)')
    parser.add_argument('--no-live', dest='live', action='store_false', default=None,
                        help='disable live server data')
    parser.add_argument('--pt', dest='pt', action='store_true', default=None,
                        help='run public test server data (disabled by default)')
    parser.add_argument('--no-pt', dest='pt', action='store_false', default=None,
                        help='disable public test server data')
    parser.add_argument('--client', default=None,
                        help='client skeleton root directory; live/pt are isolated under <client>/{live,pt} '
                             '(default: <repo>/.client)')
    parser.add_argument('--no-sync', action='store_true', default=None,
                        help='skip WGC manifest sync and use client dir as-is')
    parser.add_argument('--output-gameparams', dest='output_gameparams', action='store_true', default=None,
                        help='publish GameParams.data into output dir (disabled by default)')
    parser.add_argument('--no-output-gameparams', dest='output_gameparams', action='store_false', default=None,
                        help='do not publish GameParams.data even if enabled in config')
    parser.add_argument('--upload', dest='upload', action='store_true', default=None,
                        help='enable SSH upload after build (disabled by default)')
    parser.add_argument('--no-upload', dest='upload', action='store_false', default=None,
                        help='disable upload even if enabled in config')
    parser.add_argument('--upload-live', dest='upload_live', action='store_true', default=None,
                        help='upload live output when upload is enabled (default: true)')
    parser.add_argument('--no-upload-live', dest='upload_live', action='store_false', default=None,
                        help='do not upload live output')
    parser.add_argument('--upload-pt', dest='upload_pt', action='store_true', default=None,
                        help='upload public test output when upload is enabled (default: true)')
    parser.add_argument('--no-upload-pt', dest='upload_pt', action='store_false', default=None,
                        help='do not upload public test output')
    parser.add_argument('--ssh-host', help='SSH host')
    parser.add_argument('--ssh-port', type=int, default=None, help='SSH port (default: 22)')
    parser.add_argument('--ssh-retries', type=int, default=None,
                        help='SSH upload retries after a failure (default: 3)')
    parser.add_argument('--ssh-user', default=None, help='SSH user (default: current OS user)')
    parser.add_argument('--ssh-key', help='SSH private key file (e.g. ~/.ssh/id_ed25519)')
    parser.add_argument('--ssh-password', help='SSH password (used when --ssh-key is not given)')
    parser.add_argument('--ssh-remote', help='remote target directory')
    args = parser.parse_args()

    cfg = load_config(os.path.abspath(args.config))

    out_value = _pick(args.out, cfg, 'out', DEFAULT_CONFIG['out'])
    if os.path.isabs(out_value):
        out_base = out_value
    elif args.out is not None:
        out_base = os.path.abspath(out_value)
    else:
        out_base = os.path.abspath(os.path.join(ROOT, out_value))

    live = bool(_pick(args.live, cfg, 'live', DEFAULT_CONFIG['live']))
    pt = bool(_pick(args.pt, cfg, 'pt', DEFAULT_CONFIG['pt']))
    if not live and not pt:
        parser.error('at least one of live/pt must be enabled')
    no_sync = bool(_pick(args.no_sync, cfg, 'no_sync', DEFAULT_CONFIG['no_sync']))
    output_gameparams = bool(_pick(args.output_gameparams, cfg, 'output_gameparams', DEFAULT_CONFIG['output_gameparams']))
    client_value = _pick(args.client, cfg, 'client', DEFAULT_CONFIG['client'])
    if client_value:
        client_root = os.path.abspath(client_value) if args.client is not None else os.path.abspath(os.path.join(ROOT, client_value))
    else:
        client_root = os.path.join(ROOT, '.client')

    upload = bool(_pick(args.upload, cfg, 'upload', DEFAULT_CONFIG['upload']))
    upload_live = bool(_pick(args.upload_live, cfg, 'upload_live', DEFAULT_CONFIG['upload_live']))
    upload_pt = bool(_pick(args.upload_pt, cfg, 'upload_pt', DEFAULT_CONFIG['upload_pt']))
    ssh_host = str(_pick(args.ssh_host, cfg, 'ssh_host', DEFAULT_CONFIG['ssh_host']))
    ssh_port = int(_pick(args.ssh_port, cfg, 'ssh_port', DEFAULT_CONFIG['ssh_port']))
    ssh_retries = int(_pick(args.ssh_retries, cfg, 'ssh_retries', DEFAULT_CONFIG['ssh_retries']))
    ssh_user = str(_pick(args.ssh_user, cfg, 'ssh_user', DEFAULT_CONFIG['ssh_user'])) or getpass.getuser()
    ssh_key = str(_pick(args.ssh_key, cfg, 'ssh_key', DEFAULT_CONFIG['ssh_key']))
    ssh_password = str(_pick(args.ssh_password, cfg, 'ssh_password', DEFAULT_CONFIG['ssh_password']))
    ssh_remote = str(_pick(args.ssh_remote, cfg, 'ssh_remote', DEFAULT_CONFIG['ssh_remote']))

    any_upload = upload and ((live and upload_live) or (pt and upload_pt))
    if any_upload and (not ssh_host or not ssh_remote):
        parser.error('--upload requires --ssh-host and --ssh-remote (CLI or config.json)')

    os.chdir(SCRIPTS)

    try:
        for mode_key, game_id, out_subdir, client_subdir in MODE_SPECS:
            if not (live if mode_key == 'live' else pt):
                continue
            client_dir = os.path.join(client_root, client_subdir)
            out_dir = os.path.join(out_base, out_subdir)
            log("=== {} ({}) ===".format(mode_key, game_id))

            version = None
            need_build = True
            if not no_sync:
                info = sync_client(game_id, client_dir)
                version = info.get('version')
                if info.get('up_to_date') and _output_is_current(out_dir, version, output_gameparams):
                    need_build = False
                elif info.get('up_to_date'):
                    log("Output {} is missing or outdated for {}".format(out_dir, version))

            if need_build:
                build_output(client_dir, out_dir, output_gameparams)
                _write_json(os.path.join(out_dir, BUILD_MARKER), {
                    'version': version,
                    'output_gameparams': bool(output_gameparams),
                    'built_at': time.strftime('%Y-%m-%dT%H:%M:%S%z'),
                })
            else:
                log("No update ({}), skipping build".format(version))
            log("Done: {}".format(out_dir))

            mode_upload = upload and (upload_live if mode_key == 'live' else upload_pt)
            if mode_upload:
                remote_root = ssh_remote.rstrip('/') or '/'
                remote_dir = posixpath.join(remote_root, out_subdir)
                need_upload = need_build or version is None or not _upload_is_current(
                    out_dir, version, ssh_host, ssh_port, ssh_user, remote_dir)
                if need_upload:
                    from upload import upload_dir
                    log("Uploading {} to {}@{}:{}".format(out_dir, ssh_user, ssh_host, remote_dir))
                    upload_dir(out_dir, ssh_host, remote_dir, user=ssh_user, port=ssh_port,
                               key_file=ssh_key, password=ssh_password, retries=ssh_retries, log=log)
                    _write_json(os.path.join(out_dir, UPLOAD_MARKER), {
                        'version': version,
                        'host': ssh_host,
                        'port': ssh_port,
                        'user': ssh_user,
                        'remote': remote_dir,
                        'uploaded_at': time.strftime('%Y-%m-%dT%H:%M:%S%z'),
                    })
                else:
                    log("Upload already up to date for {}, skipping upload".format(version))
    except Exception as e:
        traceback.print_exc()
        log(e)
        sys.exit(1)
