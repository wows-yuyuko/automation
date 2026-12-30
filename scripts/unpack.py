import glob
import json
import os
import shutil
import struct
import subprocess
import sys
import traceback

import build_wowsunpack
from gameparams_decode import decode_gameparams
from pack_assets import pack_app_assets
from wgc_client import LANGS

SPACE_FILES = ('space.settings', 'minimap.png', 'minimap_water.png', 'screen.png', 'underwater.png', 'macro.png')


def _reset_dir(dirname):
    """Remove a directory if it exists and create a new one."""
    if os.path.exists(dirname):
        shutil.rmtree(dirname)
    os.makedirs(dirname)


def _move_dir(src, dest):
    """Move src to dest, replacing dest if it exists."""
    if os.path.exists(dest):
        shutil.rmtree(dest)
    if os.path.exists(src):
        shutil.move(src, dest)
        print("moved {} -> {}".format(src, dest))
    else:
        print("skip move, missing source: {}".format(src))


def _latest_bin(game_dir):
    bin_dir = os.path.join(game_dir, 'bin')
    dirs = [f for f in os.listdir(bin_dir) if f.isdigit() and os.path.isdir(os.path.join(bin_dir, f))]
    if not dirs:
        raise FileNotFoundError("No build folders found in: " + bin_dir)
    return max(dirs, key=int)


def run_wowsunpack(exe, game_dir, args):
    bin_folder = _latest_bin(game_dir)
    cmd = [
        exe,
        '-i', os.path.join(game_dir, 'bin', bin_folder, 'idx'),
        '-p', os.path.join(game_dir, 'res_packages'),
    ] + args
    print(' '.join(cmd))
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors='replace')
    if p.stdout.strip():
        print(p.stdout.rstrip())
    if p.stderr.strip():
        print(p.stderr.rstrip())
    if p.returncode != 0:
        raise RuntimeError("wowsunpack failed: {}".format(' '.join(args)))
    return p


def decode_mo(path):
    data = open(path, 'rb').read()
    magic = struct.unpack_from('<I', data, 0)[0]
    if magic == 0x950412de:
        endian = '<'
    elif magic == 0xde120495:
        endian = '>'
    else:
        raise ValueError("invalid .mo magic: {}".format(hex(magic)))
    _, count, orig_off, trans_off = struct.unpack_from(endian + 'IIII', data, 4)
    result = {}
    for i in range(count):
        klen, koff = struct.unpack_from(endian + 'II', data, orig_off + i * 8)
        vlen, voff = struct.unpack_from(endian + 'II', data, trans_off + i * 8)
        key = data[koff:koff + klen].decode('utf-8')
        result[key] = data[voff:voff + vlen].decode('utf-8')
    result.pop('', None)
    return result


def decode_languages(game_dir):
    _reset_dir('langs')
    bin_folder = _latest_bin(game_dir)
    texts_dir = os.path.join(game_dir, 'bin', bin_folder, 'res', 'texts')
    for lang in LANGS:
        mo_path = os.path.join(texts_dir, lang, 'LC_MESSAGES', 'global.mo')
        if not os.path.isfile(mo_path):
            print("skip missing language: {}".format(mo_path))
            continue
        decoded = decode_mo(mo_path)
        with open(os.path.join('langs', '{}_lang.json'.format(lang)), 'w', encoding='utf-8') as f:
            f.write(json.dumps(decoded, ensure_ascii=False))


def pack_extra_assets(output_path='./assets'):
    """Add ammo/ and modules/ subdirs that pack_app_assets does not handle."""
    ammo_src = 'gui/ammo'
    ammo_dst = os.path.join(output_path, 'ammo')
    if os.path.exists(ammo_dst):
        shutil.rmtree(ammo_dst)
    count = 0
    if os.path.isdir(ammo_src):
        for root, dirs, files in os.walk(ammo_src):
            rel = os.path.relpath(root, ammo_src)
            dest_dir = ammo_dst if rel == '.' else os.path.join(ammo_dst, rel)
            for f in files:
                if not f.lower().endswith('.png'):
                    continue
                os.makedirs(dest_dir, exist_ok=True)
                shutil.copy2(os.path.join(root, f), os.path.join(dest_dir, f))
                count += 1
    print("packed {} ammo icons".format(count))

    modules_dst = os.path.join(output_path, 'modules')
    if os.path.exists(modules_dst):
        shutil.rmtree(modules_dst)
    os.makedirs(modules_dst)
    count = 0
    if os.path.isdir('gui/modules'):
        for f in os.listdir('gui/modules'):
            if f.startswith('icon_module_') and f.lower().endswith('.png'):
                shutil.copy2(os.path.join('gui/modules', f), os.path.join(modules_dst, f))
                count += 1
    print("packed {} module icons".format(count))


def pack_static_assets():
    """Build the standalone asset dirs: battle_hud/, minimap-type/, ribbons/, ship-silhouettes/."""
    _reset_dir('battle_hud')
    _move_dir('gui/battle_hud/icon_frag', 'battle_hud/icon_frag')
    _move_dir('gui/powerups/drops', 'battle_hud/buff')

    _reset_dir('minimap-type')
    _move_dir('gui/battle_hud/markers_minimap/plane', 'minimap-type/plane')
    # tactical-map fallback icons live under markers/plane, not markers_minimap
    for rel in ('own_tactical_map.png', os.path.join('controllable', 'own_tactical_map.png')):
        src = os.path.join('gui/battle_hud/markers/plane', rel)
        dst = os.path.join('minimap-type/plane', rel)
        if os.path.isfile(src):
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)

    _move_dir('gui/ribbons', 'ribbons')
    _move_dir('gui/ships_silhouettes', 'ship-silhouettes')


def compress_pngs():
    if os.name == 'nt':
        candidates = [os.path.join('..', 'pngquant', 'pngquant.exe')]
    else:
        candidates = [os.path.join('..', 'pngquant', 'pngquant'), shutil.which('pngquant')]
    exe = next((c for c in candidates if c and os.path.isfile(c)), None)
    if not exe:
        print("pngquant not found, skip PNG compression")
        return
    files = sorted(glob.glob(os.path.join('assets', '*', '*.png')))
    print("Compressing {} png files with {} ...".format(len(files), exe))
    for i in range(0, len(files), 200):
        subprocess.run([exe, '--ext', '.png', '--force'] + files[i:i + 200], check=False)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: %s <path to WoWs folder>" % sys.argv[0])
        sys.exit(1)

    try:
        game_path = os.path.abspath(sys.argv[1])
        exe = build_wowsunpack.ensure()

        for d in ('content', 'gui', 'spaces', 'langs', 'assets', 'battle_hud', 'minimap-type',
                  'ribbons', 'ship-silhouettes', 'scripts', 'constants'):
            if os.path.exists(d):
                shutil.rmtree(d)

        extract_patterns = [
            '/content/*.data',
            '/scripts/*',
            '/gui/data/constants/*',
            '/gui/*.png',
            '/gui/*.jpg',
        ]
        extract_patterns += ['/spaces/*/' + f for f in SPACE_FILES]
        run_wowsunpack(exe, game_path, ['extract', '-o', '.'] + extract_patterns)

        decode_gameparams(os.path.join('content', 'GameParams.data'), 'GameParams-0.json')

        decode_languages(game_path)
        pack_app_assets('gui', './assets')
        pack_extra_assets('./assets')
        pack_static_assets()
        compress_pngs()
    except Exception as e:
        print("Error: %s" % e)
        traceback.print_exc()
        sys.exit(1)
