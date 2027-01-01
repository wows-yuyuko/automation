import argparse
import getpass
import json
import os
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
        'shipdata': False,
        'shipdata_out': 'shipdata/live',
        'upload': False,
        'upload_gameparams': False,
        'ssh_host': '',
        'ssh_port': 22,
        'ssh_retries': 3,
        'ssh_user': '',
        'ssh_key': '',
        'ssh_password': '',
        'ssh_remote': '',
    },
    'pt': {
        'enabled': False,
        'out': 'out/public_test',
        'client': '.client/pt',
        'no_sync': False,
        'incremental': True,
        'download_models': False,
        'shipdata': False,
        'shipdata_out': 'shipdata/public_test',
        'upload': False,
        'upload_gameparams': False,
        'ssh_host': '',
        'ssh_port': 22,
        'ssh_retries': 3,
        'ssh_user': '',
        'ssh_key': '',
        'ssh_password': '',
        'ssh_remote': '',
    },
}
SPACE_FILES = ['space.settings', 'minimap.png', 'minimap_water.png', 'screen.png', 'underwater.png', 'macro.png']
WEB_DIRS = ('assets', 'battle_hud', 'minimap-type', 'ribbons', 'ship-silhouettes', 'spaces_map', 'lang')
REPLAY_DIRS = ('scripts', 'constants', 'spaces')
MODEL_DIR = '3dmodel'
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


def _upload_is_current(out_dir, version, ssh_host, ssh_port, ssh_user, ssh_remote, upload_gameparams=False):
    marker = _read_json(os.path.join(out_dir, UPLOAD_MARKER))
    if not marker:
        return False
    return (
        marker.get('version') == version
        and marker.get('host') == ssh_host
        and int(marker.get('port', 0)) == ssh_port
        and marker.get('user') == ssh_user
        and marker.get('remote') == ssh_remote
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


def _resolve_config_path(value, cli_value=None):
    if not value:
        return ''
    if os.path.isabs(value):
        return value
    if cli_value is not None:
        return os.path.abspath(value)
    return os.path.abspath(os.path.join(ROOT, value))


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
    parser.add_argument('--shipdata-out-live', default=None, help='shipdata output directory for live')
    parser.add_argument('--shipdata-out-pt', default=None, help='shipdata output directory for public test')
    parser.add_argument('--upload', dest='upload', action='store_true', default=None,
                        help='enable SSH upload after build')
    parser.add_argument('--no-upload', dest='upload', action='store_false', default=None,
                        help='disable upload')
    parser.add_argument('--upload-gameparams', dest='upload_gameparams', action='store_true', default=None,
                        help='include GameParams.data in SSH upload')
    parser.add_argument('--no-upload-gameparams', dest='upload_gameparams', action='store_false', default=None,
                        help='exclude GameParams.data from SSH upload')
    parser.add_argument('--ssh-host', help='SSH host')
    parser.add_argument('--ssh-port', type=int, default=None, help='SSH port (default: 22)')
    parser.add_argument('--ssh-retries', type=int, default=None,
                        help='SSH upload retries after a failure (default: 3)')
    parser.add_argument('--ssh-user', default=None, help='SSH user (default: current OS user)')
    parser.add_argument('--ssh-key', help='SSH private key file (e.g. ~/.ssh/id_ed25519)')
    parser.add_argument('--ssh-password', help='SSH password (used when --ssh-key is not given)')
    parser.add_argument('--ssh-remote-live', help='remote target directory for live output')
    parser.add_argument('--ssh-remote-pt', help='remote target directory for public test output')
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
        sdo_cli = args.shipdata_out_live if mode_key == 'live' else args.shipdata_out_pt
        sdo_raw = str(_pick(sdo_cli, cfg, 'shipdata_out', MODE_DEFAULTS[mode_key]['shipdata_out']))
        shipdata_out = _resolve_config_path(sdo_raw, sdo_cli)

        upload_cli = args.upload
        upload = bool(upload_cli) if upload_cli is not None else bool(cfg.get('upload', False))
        ug_cli = args.upload_gameparams
        upload_gameparams = bool(ug_cli) if ug_cli is not None else bool(cfg.get('upload_gameparams', False))
        ssh_host = str(args.ssh_host) if args.ssh_host is not None else str(cfg.get('ssh_host', ''))
        ssh_port = int(args.ssh_port) if args.ssh_port is not None else int(cfg.get('ssh_port', 22))
        ssh_retries = int(args.ssh_retries) if args.ssh_retries is not None else int(cfg.get('ssh_retries', 3))
        ssh_user_raw = str(args.ssh_user) if args.ssh_user is not None else str(cfg.get('ssh_user', ''))
        ssh_user = ssh_user_raw or getpass.getuser()
        ssh_key = str(args.ssh_key) if args.ssh_key is not None else str(cfg.get('ssh_key', ''))
        ssh_password = str(args.ssh_password) if args.ssh_password is not None else str(cfg.get('ssh_password', ''))
        remote_cli = args.ssh_remote_live if mode_key == 'live' else args.ssh_remote_pt
        ssh_remote = str(remote_cli) if remote_cli is not None else str(cfg.get('ssh_remote', ''))

        modes[mode_key] = {
            'enabled': enabled,
            'out': out_dir,
            'client': client_dir,
            'no_sync': no_sync,
            'incremental': incremental,
            'download_models': download_models,
            'shipdata': shipdata,
            'shipdata_out': shipdata_out,
            'upload': upload,
            'upload_gameparams': upload_gameparams,
            'ssh_host': ssh_host,
            'ssh_port': ssh_port,
            'ssh_retries': ssh_retries,
            'ssh_user': ssh_user,
            'ssh_key': ssh_key,
            'ssh_password': ssh_password,
            'ssh_remote': ssh_remote,
        }

    enabled_modes = [k for k in ('live', 'pt') if modes[k]['enabled']]
    if not enabled_modes:
        parser.error('at least one of live/pt must be enabled')
    for k in enabled_modes:
        m = modes[k]
        if m['shipdata'] and not m['shipdata_out']:
            parser.error('{} shipdata requires shipdata_out (config or CLI)'.format(k))
        if m['upload'] and m['ssh_remote'] and not m['ssh_host']:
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
                sd_out = m['shipdata_out']
                sd_in = os.path.join(out_dir, 'replay', str(version), 'GameParams.data') if version else ''
                if not os.path.isfile(sd_in):
                    sd_in = os.path.join(SCRIPTS, 'content', 'GameParams.data')
                if not os.path.isfile(sd_in):
                    raise FileNotFoundError("GameParams.data not found for shipdata")
                log("Generating shipdata for {} into {}".format(mode_key, sd_out))
                run_shipdata(sd_in, sd_out, version=version, log=log)
                log("Shipdata done: {}".format(sd_out))

            if m['upload']:
                remote_dir = m['ssh_remote']
                if not remote_dir:
                    log("ssh_remote is empty, skipping upload for {}".format(mode_key))
                else:
                    need_upload = need_build or version is None or not _upload_is_current(
                        out_dir, version, m['ssh_host'], m['ssh_port'], m['ssh_user'], remote_dir,
                        m['upload_gameparams'])
                    if need_upload:
                        from upload import upload_dir
                        log("Uploading {} to {}@{}:{}".format(out_dir, m['ssh_user'], m['ssh_host'], remote_dir))
                        upload_dir(out_dir, m['ssh_host'], remote_dir, user=m['ssh_user'], port=m['ssh_port'],
                                   key_file=m['ssh_key'], password=m['ssh_password'], retries=m['ssh_retries'],
                                   skip_names=() if m['upload_gameparams'] else ('GameParams.data',),
                                   state_file=upload_state_file, log=log)
                        _write_json(os.path.join(out_dir, UPLOAD_MARKER), {
                            'version': version,
                            'host': m['ssh_host'],
                            'port': m['ssh_port'],
                            'user': m['ssh_user'],
                            'remote': remote_dir,
                            'upload_gameparams': bool(m['upload_gameparams']),
                            'uploaded_at': time.strftime('%Y-%m-%dT%H:%M:%S%z'),
                        })
                    else:
                        log("Upload already up to date for {}, skipping upload".format(version))
    except Exception as e:
        traceback.print_exc()
        log(e)
        sys.exit(1)
