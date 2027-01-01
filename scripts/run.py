import argparse
import getpass
import hashlib
import json
import os
import posixpath
import shutil
import subprocess
import sys
import time
import traceback
import xml.etree.ElementTree as ET

from shipdata import JAR_NAME as SHIPDATA_JAR, run_shipdata
from constants_gen import ensure_constants
from replay_wowsinfo import build_replay_wowsinfo
from wgc_client import sync_client

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.dirname(os.path.abspath(__file__))
LIVE_GAME = "WOWS.WW.PRODUCTION"
PT_GAME = "WOWS.PT.PRODUCTION"
# (mode, game id, default config filename)
MODE_SPECS = (
    ('live', LIVE_GAME, 'config.live.json'),
    ('pt', PT_GAME, 'config.pt.json'),
)
MODE_DEFAULTS = {
    'live': {
        'enabled': True,
        'out': 'out/live',
        'client': '.client/live',
        'no_sync': False,
        'incremental': True,
        'download_models': False,
        'shipdata': True,
        'upload': False,
        'upload_gameparams': False,
        'upload_web_only_shipdata': False,
        'ssh_host': '',
        'ssh_port': 22,
        'ssh_retries': 3,
        'ssh_user': '',
        'ssh_key': '',
        'ssh_password': '',
        'ssh_remote_replay': '',
        'ssh_remote_web': '',
        'ssh_remote_3dmodel': '',
        'ssh_remote_ship_changes': '',
    },
    'pt': {
        'enabled': False,
        'out': 'out/public_test',
        'client': '.client/pt',
        'no_sync': False,
        'incremental': True,
        'download_models': False,
        'shipdata': True,
        'upload': False,
        'upload_gameparams': False,
        'upload_web_only_shipdata': False,
        'ssh_host': '',
        'ssh_port': 22,
        'ssh_retries': 3,
        'ssh_user': '',
        'ssh_key': '',
        'ssh_password': '',
        'ssh_remote_replay': '',
        'ssh_remote_web': '',
        'ssh_remote_3dmodel': '',
        'ssh_remote_ship_changes': '',
    },
}
SPACE_FILES = ['space.settings', 'minimap.png', 'minimap_water.png', 'screen.png', 'underwater.png', 'macro.png']
WEB_DIRS = ('assets', 'battle_hud', 'minimap-type', 'ribbons', 'ship-silhouettes', 'spaces_map', 'lang')
REPLAY_DIRS = ('scripts', 'constants', 'spaces')
MODEL_DIR = '3dmodel'
UPLOAD_PARTS = ('replay', 'web', '3dmodel', 'ship_changes')
BUILD_MARKER = '.wows_build.json'
UPLOAD_MARKER = '.wows_upload.json'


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


def build_output(client_path: str, out_dir: str, version: str) -> None:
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

    web_dir = os.path.join(out_dir, 'web')
    replay_dir = os.path.join(out_dir, 'replay', version)
    model_dir = os.path.join(out_dir, MODEL_DIR)
    for d in (web_dir, replay_dir, model_dir):
        os.makedirs(d)

    # web: browser static assets
    for name in ('assets', 'battle_hud', 'minimap-type', 'ribbons', 'ship-silhouettes', 'lang'):
        move('./' + name, os.path.join(web_dir, name))
    copy_filtered('spaces', os.path.join(web_dir, 'spaces_map'),
                  [f for f in SPACE_FILES if f != 'space.settings'])

    # replay: version-scoped data for wows-replay-wg
    move('./content/GameParams.data', os.path.join(replay_dir, 'GameParams.data'))
    copy_filtered('spaces', os.path.join(replay_dir, 'spaces'), ['space.settings'])
    move('./scripts', os.path.join(replay_dir, 'scripts'))
    move('./gui/data/constants', os.path.join(replay_dir, 'constants'))
    counts = build_replay_wowsinfo('wowsinfo.json', os.path.join(replay_dir, 'wowsinfo.json'))
    log("replay wowsinfo.json: {}".format(', '.join('{}={}'.format(k, v) for k, v in counts.items())))


def _read_json(path):
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return None


def _write_json(path, data):
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=2)


def _client_version(client_dir):
    state = _read_json(os.path.join(client_dir, '.wgc_client.json'))
    if isinstance(state, dict) and state.get('version'):
        return state['version']
    try:
        node = ET.parse(os.path.join(client_dir, 'game_info.xml')).getroot().find('version')
        if node is not None and node.get('installed'):
            return node.get('installed')
    except Exception:
        pass
    return None


def _output_is_current(out_dir, version):
    if not os.path.isdir(out_dir) or not version:
        return False
    marker = _read_json(os.path.join(out_dir, BUILD_MARKER))
    if not marker or marker.get('version') != version:
        return False
    web_dir = os.path.join(out_dir, 'web')
    replay_dir = os.path.join(out_dir, 'replay', str(version))
    if not all(os.path.isdir(os.path.join(web_dir, d)) for d in WEB_DIRS):
        return False
    if not all(os.path.isdir(os.path.join(replay_dir, d)) for d in REPLAY_DIRS):
        return False
    if not os.path.isfile(os.path.join(replay_dir, 'GameParams.data')):
        return False
    if not os.path.isfile(os.path.join(replay_dir, 'wowsinfo.json')):
        return False
    return True


def _upload_is_current(out_dir, version, ssh_host, ssh_port, ssh_user, ssh_remotes, upload_gameparams=False):
    marker = _read_json(os.path.join(out_dir, UPLOAD_MARKER))
    if not marker:
        return False
    return (
        marker.get('version') == version
        and marker.get('host') == ssh_host
        and int(marker.get('port', 0)) == ssh_port
        and marker.get('user') == ssh_user
        and marker.get('targets') == ssh_remotes
        and bool(marker.get('upload_gameparams')) == bool(upload_gameparams)
    )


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


def load_mode_config(path, mode):
    data = load_config(path)
    cfg = dict(MODE_DEFAULTS[mode])
    for k, v in data.items():
        if v is not None:
            cfg[k] = v
    return cfg


def _pick(cli_value, cfg, key, default):
    """CLI argument wins over config.json, which wins over the built-in default."""
    if cli_value is not None:
        return cli_value
    value = cfg.get(key, default)
    return default if value is None else value


def _ship_json_files(out_dir):
    ships_dir = os.path.join(out_dir, 'web', 'wows-info', 'ships')
    if not os.path.isdir(ships_dir):
        return {}
    return {os.path.splitext(name)[0]: os.path.join(ships_dir, name)
            for name in os.listdir(ships_dir) if name.endswith('.json')}


def _file_digest(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.digest()


def write_ship_changes(live_out, pt_out, target_path, log=log):
    """Compare live/pt shipdata ships/<shipId>.json and write [{shipId, changed}]."""
    live_files = _ship_json_files(live_out)
    pt_files = _ship_json_files(pt_out)
    if not live_files or not pt_files:
        log("Ship changes: shipdata output missing (live={}, pt={}), skipping".format(
            len(live_files), len(pt_files)))
        return None
    ids = sorted(set(live_files) | set(pt_files),
                 key=lambda x: (0, int(x)) if x.isdigit() else (1, x))
    rows = []
    changed = 0
    for sid in ids:
        lp = live_files.get(sid)
        pp = pt_files.get(sid)
        diff = lp is None or pp is None or _file_digest(lp) != _file_digest(pp)
        if diff:
            changed += 1
        rows.append({'shipId': int(sid) if sid.isdigit() else sid, 'changed': diff})
    os.makedirs(os.path.dirname(os.path.abspath(target_path)), exist_ok=True)
    _write_json(target_path, rows)
    log("Ship changes: {}/{} changed -> {}".format(changed, len(rows), target_path))
    return target_path


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description="Unpack WoWs client (skeleton) and build data output")
    parser.add_argument('--config-live', default=None,
                        help='live config JSON (default: <repo>/config.live.json)')
    parser.add_argument('--config-pt', default=None,
                        help='public test config JSON (default: <repo>/config.pt.json)')
    parser.add_argument('--out', default=None,
                        help='override output root for all servers: live -> <out>/live, pt -> <out>/public_test')
    parser.add_argument('--live', dest='live', action='store_true', default=None,
                        help='run live server data')
    parser.add_argument('--no-live', dest='live', action='store_false', default=None,
                        help='disable live server data')
    parser.add_argument('--pt', dest='pt', action='store_true', default=None,
                        help='run public test server data')
    parser.add_argument('--no-pt', dest='pt', action='store_false', default=None,
                        help='disable public test server data')
    parser.add_argument('--client', default=None,
                        help='override client skeleton root for all servers: <client>/{live,pt}')
    parser.add_argument('--no-sync', action='store_true', default=None,
                        help='skip WGC manifest sync and use client dir as-is')
    parser.add_argument('--no-incremental', dest='incremental', action='store_false', default=None,
                        help='download full entries instead of WGC patch-chain deltas')
    parser.add_argument('--download-models-live', dest='download_models_live', action='store_true', default=None,
                        help='download model packages needed by wows-exporter-3dmodel for live')
    parser.add_argument('--no-download-models-live', dest='download_models_live', action='store_false', default=None,
                        help='do not download model packages for live')
    parser.add_argument('--download-models-pt', dest='download_models_pt', action='store_true', default=None,
                        help='download model packages needed by wows-exporter-3dmodel for public test')
    parser.add_argument('--no-download-models-pt', dest='download_models_pt', action='store_false', default=None,
                        help='do not download model packages for public test')
    parser.add_argument('--shipdata-live', dest='shipdata_live', action='store_true', default=None,
                        help='run shipdata compiler for live after build')
    parser.add_argument('--no-shipdata-live', dest='shipdata_live', action='store_false', default=None,
                        help='disable shipdata compiler for live')
    parser.add_argument('--shipdata-pt', dest='shipdata_pt', action='store_true', default=None,
                        help='run shipdata compiler for public test after build')
    parser.add_argument('--no-shipdata-pt', dest='shipdata_pt', action='store_false', default=None,
                        help='disable shipdata compiler for public test')
    parser.add_argument('--upload', dest='upload', action='store_true', default=None,
                        help='enable SSH upload after build')
    parser.add_argument('--no-upload', dest='upload', action='store_false', default=None,
                        help='disable upload')
    parser.add_argument('--upload-gameparams', dest='upload_gameparams', action='store_true', default=None,
                        help='include GameParams.data in SSH upload')
    parser.add_argument('--no-upload-gameparams', dest='upload_gameparams', action='store_false', default=None,
                        help='exclude GameParams.data from SSH upload')
    for mode_key in ('live', 'pt'):
        parser.add_argument('--upload-web-only-shipdata-' + mode_key,
                            dest='upload_web_only_shipdata_' + mode_key,
                            action='store_true', default=None,
                            help='upload only web/wows-info (shipdata) for ' + mode_key)
        parser.add_argument('--no-upload-web-only-shipdata-' + mode_key,
                            dest='upload_web_only_shipdata_' + mode_key,
                            action='store_false', default=None,
                            help='upload full web directory for ' + mode_key)
    parser.add_argument('--ssh-host', help='SSH host')
    parser.add_argument('--ssh-port', type=int, default=None, help='SSH port (default: 22)')
    parser.add_argument('--ssh-retries', type=int, default=None,
                        help='SSH upload retries after a failure (default: 3)')
    parser.add_argument('--ssh-user', default=None, help='SSH user (default: current OS user)')
    parser.add_argument('--ssh-key', help='SSH private key file (e.g. ~/.ssh/id_ed25519)')
    parser.add_argument('--ssh-password', help='SSH password (used when --ssh-key is not given)')
    for part in UPLOAD_PARTS:
        for mode_key, _gid, _cfg in MODE_SPECS:
            parser.add_argument(
                '--ssh-remote-{}-{}'.format(part.replace('_', '-'), mode_key),
                dest='ssh_remote_{}_{}'.format(part, mode_key), default=None,
                help='remote upload path for {} ({})'.format(part, mode_key))
    args = parser.parse_args()

    out_override = os.path.abspath(args.out) if args.out is not None else None
    client_override = os.path.abspath(args.client) if args.client is not None else None
    modes = {}
    for mode_key, game_id, default_cfg in MODE_SPECS:
        cfg_arg = args.config_live if mode_key == 'live' else args.config_pt
        cfg_path = os.path.abspath(cfg_arg) if cfg_arg else os.path.join(ROOT, default_cfg)
        cfg = load_mode_config(cfg_path, mode_key)
        mode_cli = args.live if mode_key == 'live' else args.pt
        enabled = bool(_pick(mode_cli, cfg, 'enabled', MODE_DEFAULTS[mode_key]['enabled']))

        if out_override is not None:
            out_dir = os.path.join(out_override, 'live' if mode_key == 'live' else 'public_test')
        else:
            out_raw = str(cfg.get('out') or MODE_DEFAULTS[mode_key]['out'])
            out_dir = out_raw if os.path.isabs(out_raw) else os.path.abspath(os.path.join(ROOT, out_raw))

        if client_override is not None:
            client_dir = os.path.join(client_override, mode_key)
        else:
            client_raw = str(cfg.get('client') or MODE_DEFAULTS[mode_key]['client'])
            client_dir = client_raw if os.path.isabs(client_raw) else os.path.abspath(os.path.join(ROOT, client_raw))

        no_sync = bool(_pick(args.no_sync, cfg, 'no_sync', MODE_DEFAULTS[mode_key]['no_sync']))
        incremental = bool(_pick(args.incremental, cfg, 'incremental', MODE_DEFAULTS[mode_key]['incremental']))
        dm_cli = args.download_models_live if mode_key == 'live' else args.download_models_pt
        download_models = bool(_pick(dm_cli, cfg, 'download_models', MODE_DEFAULTS[mode_key]['download_models']))
        sd_cli = args.shipdata_live if mode_key == 'live' else args.shipdata_pt
        shipdata = bool(_pick(sd_cli, cfg, 'shipdata', MODE_DEFAULTS[mode_key]['shipdata']))

        upload_cli = args.upload
        upload = bool(upload_cli) if upload_cli is not None else bool(cfg.get('upload', False))
        ug_cli = args.upload_gameparams
        upload_gameparams = bool(ug_cli) if ug_cli is not None else bool(cfg.get('upload_gameparams', False))
        uws_cli = args.upload_web_only_shipdata_live if mode_key == 'live' else args.upload_web_only_shipdata_pt
        upload_web_only_shipdata = bool(_pick(uws_cli, cfg, 'upload_web_only_shipdata', False))
        ssh_host = str(args.ssh_host) if args.ssh_host is not None else str(cfg.get('ssh_host', ''))
        ssh_port = int(args.ssh_port) if args.ssh_port is not None else int(cfg.get('ssh_port', 22))
        ssh_retries = int(args.ssh_retries) if args.ssh_retries is not None else int(cfg.get('ssh_retries', 3))
        ssh_user_raw = str(args.ssh_user) if args.ssh_user is not None else str(cfg.get('ssh_user', ''))
        ssh_user = ssh_user_raw or getpass.getuser()
        ssh_key = str(args.ssh_key) if args.ssh_key is not None else str(cfg.get('ssh_key', ''))
        ssh_password = str(args.ssh_password) if args.ssh_password is not None else str(cfg.get('ssh_password', ''))
        ssh_remotes = {}
        for part in UPLOAD_PARTS:
            cli_val = getattr(args, 'ssh_remote_{}_{}'.format(part, mode_key))
            ssh_remotes[part] = (str(cli_val) if cli_val is not None
                                 else str(cfg.get('ssh_remote_' + part, '') or ''))

        modes[mode_key] = {
            'enabled': enabled,
            'out': out_dir,
            'client': client_dir,
            'no_sync': no_sync,
            'incremental': incremental,
            'download_models': download_models,
            'shipdata': shipdata,
            'upload': upload,
            'upload_gameparams': upload_gameparams,
            'upload_web_only_shipdata': upload_web_only_shipdata,
            'ssh_host': ssh_host,
            'ssh_port': ssh_port,
            'ssh_retries': ssh_retries,
            'ssh_user': ssh_user,
            'ssh_key': ssh_key,
            'ssh_password': ssh_password,
            'ssh_remotes': ssh_remotes,
        }

    enabled_modes = [k for k in ('live', 'pt') if modes[k]['enabled']]
    if not enabled_modes:
        parser.error('at least one of live/pt must be enabled')
    for k in enabled_modes:
        m = modes[k]
        if m['upload'] and any(m['ssh_remotes'].values()) and not m['ssh_host']:
            parser.error('{} upload requires ssh_host (config or CLI)'.format(k))
    if any(modes[k]['shipdata'] for k in enabled_modes) and not os.path.isfile(os.path.join(ROOT, SHIPDATA_JAR)):
        parser.error('shipdata enabled but jar not found: {}'.format(SHIPDATA_JAR))

    os.chdir(SCRIPTS)

    try:
        for mode_key, game_id, _default_cfg in MODE_SPECS:
            m = modes[mode_key]
            if not m['enabled']:
                continue
            client_dir = m['client']
            out_dir = m['out']
            upload_state_file = os.path.join(os.path.dirname(out_dir), '.wows_upload_state', mode_key + '.json')
            log("=== {} ({}) ===".format(mode_key, game_id))

            version = None
            need_build = True
            if not m['no_sync']:
                info = sync_client(game_id, client_dir, download_models=m['download_models'],
                                   incremental=m['incremental'])
                version = info.get('version')
                if not info.get('version_changed') and _output_is_current(out_dir, version):
                    need_build = False
                elif info.get('up_to_date'):
                    log("Output {} is missing or outdated for {}".format(out_dir, version))
            if not version:
                version = _client_version(client_dir)

            if need_build:
                if not version:
                    raise RuntimeError("cannot determine game version for {} (no sync result and no client game_info.xml)".format(mode_key))
                build_output(client_dir, out_dir, version)
                marker = {
                    'version': version,
                    'built_at': time.strftime('%Y-%m-%dT%H:%M:%S%z'),
                }
                _write_json(os.path.join(out_dir, BUILD_MARKER), marker)
                _write_json(os.path.join(out_dir, 'web', BUILD_MARKER), marker)
            else:
                log("No update ({}), skipping build".format(version))
            log("Done: {}".format(out_dir))

            try:
                ensure_constants(out_dir, client_dir, mode_key, version=version, log=log, project_root=ROOT)
            except Exception as e:
                log("constants generation failed: {}".format(e))

            if m['shipdata']:
                sd_out = os.path.join(out_dir, 'web', 'wows-info')
                if not need_build and os.path.isfile(os.path.join(sd_out, 'manifest.json')):
                    log("Shipdata already up to date for {}, skipping".format(version))
                else:
                    sd_in = os.path.join(out_dir, 'replay', str(version), 'GameParams.data') if version else ''
                    if not os.path.isfile(sd_in):
                        sd_in = os.path.join(SCRIPTS, 'content', 'GameParams.data')
                    if not os.path.isfile(sd_in):
                        raise FileNotFoundError("GameParams.data not found for shipdata")
                    log("Generating shipdata for {} into {}".format(mode_key, sd_out))
                    run_shipdata(sd_in, sd_out, version=version, log=log)
                    log("Shipdata done: {}".format(sd_out))

            if m['upload']:
                remotes = m['ssh_remotes']
                if not any(remotes.values()):
                    log("ssh_remote_* is empty, skipping upload for {}".format(mode_key))
                else:
                    need_upload = need_build or version is None or not _upload_is_current(
                        out_dir, version, m['ssh_host'], m['ssh_port'], m['ssh_user'], remotes,
                        m['upload_gameparams'])
                    if need_upload:
                        from upload import upload_dir, upload_file
                        out_parent = os.path.dirname(out_dir)
                        state_dir = os.path.dirname(upload_state_file)
                        web_src = os.path.join(out_dir, 'web', 'wows-info') if m['upload_web_only_shipdata'] \
                            else os.path.join(out_dir, 'web')
                        parts = {
                            'replay': (os.path.join(out_dir, 'replay', str(version)), 'dir',
                                       () if m['upload_gameparams'] else ('GameParams.data',)),
                            # version marker is uploaded after web content and ship-changes.json
                            'web': (web_src, 'dir', (BUILD_MARKER,)),
                            '3dmodel': (os.path.join(out_dir, MODEL_DIR), 'dir', ()),
                            'ship_changes': (os.path.join(out_parent, 'ship-changes.json'), 'file', ()),
                        }
                        for part in UPLOAD_PARTS:
                            remote = remotes.get(part)
                            if not remote:
                                continue
                            local_path, kind, skip = parts[part]
                            if not os.path.exists(local_path):
                                log("upload {}: missing {}, skipping".format(part, local_path))
                                continue
                            part_state = os.path.join(state_dir, '{}-{}.json'.format(mode_key, part))
                            remote_target = remote
                            if part == 'replay':
                                # keep the version directory under the configured replay root
                                remote_target = posixpath.join(remote.rstrip('/'), str(version))
                            log("Uploading {} {} to {}@{}:{}".format(
                                part, local_path, m['ssh_user'], m['ssh_host'], remote_target))
                            if kind == 'file':
                                upload_file(local_path, m['ssh_host'], remote, user=m['ssh_user'],
                                            port=m['ssh_port'], key_file=m['ssh_key'], password=m['ssh_password'],
                                            retries=m['ssh_retries'], state_file=part_state, log=log)
                            else:
                                upload_dir(local_path, m['ssh_host'], remote_target, user=m['ssh_user'],
                                           port=m['ssh_port'], key_file=m['ssh_key'], password=m['ssh_password'],
                                           retries=m['ssh_retries'], skip_names=skip,
                                           state_file=part_state, log=log)
                        web_remote = remotes.get('web')
                        if web_remote and not m['upload_web_only_shipdata']:
                            marker_path = os.path.join(out_dir, 'web', BUILD_MARKER)
                            if os.path.isfile(marker_path):
                                marker_state = os.path.join(state_dir, '{}-web-marker.json'.format(mode_key))
                                log("Uploading web marker {} to {}@{}:{}".format(
                                    marker_path, m['ssh_user'], m['ssh_host'], web_remote))
                                upload_file(marker_path, m['ssh_host'], web_remote, user=m['ssh_user'],
                                            port=m['ssh_port'], key_file=m['ssh_key'], password=m['ssh_password'],
                                            retries=m['ssh_retries'], state_file=marker_state, log=log)
                        _write_json(os.path.join(out_dir, UPLOAD_MARKER), {
                            'version': version,
                            'host': m['ssh_host'],
                            'port': m['ssh_port'],
                            'user': m['ssh_user'],
                            'targets': remotes,
                            'upload_gameparams': bool(m['upload_gameparams']),
                            'uploaded_at': time.strftime('%Y-%m-%dT%H:%M:%S%z'),
                        })
                    else:
                        log("Upload already up to date for {}, skipping upload".format(version))

        if (modes['live']['enabled'] and modes['pt']['enabled']
                and modes['live']['shipdata'] and modes['pt']['shipdata']):
            live_out = os.path.abspath(modes['live']['out'])
            pt_out = os.path.abspath(modes['pt']['out'])
            base = os.path.dirname(live_out)
            if os.path.dirname(pt_out) != base:
                base = os.path.join(ROOT, 'out')
            write_ship_changes(live_out, pt_out, os.path.join(base, 'ship-changes.json'))
    except Exception as e:
        traceback.print_exc()
        log(e)
        sys.exit(1)
