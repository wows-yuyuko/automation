"""Build the flaticon asset dirs (assets/) from extracted gui/ files."""

import os
import pathlib
import shutil


def _reset_dir(dirname):
    if os.path.exists(dirname):
        shutil.rmtree(dirname)
    os.makedirs(dirname)


def _validate_dir(dirname):
    if not os.path.isdir(dirname):
        raise FileNotFoundError("Folder not found: {}".format(dirname))
    if len(os.listdir(dirname)) == 0:
        raise FileNotFoundError("Folder is empty: {}".format(dirname))


def _copy_files(src_dir, dest_dir, transform=None, keep=None):
    _reset_dir(dest_dir)
    for name in sorted(os.listdir(src_dir)):
        src = os.path.join(src_dir, name)
        if not os.path.isfile(src):
            continue
        if keep and not keep(name):
            continue
        out_name = transform(name) if transform else name
        if not out_name:
            continue
        shutil.copy(src, os.path.join(dest_dir, out_name))
    _validate_dir(dest_dir)


def pack_app_assets(gui_path='gui', output_path='./assets'):
    """Port of wowsunpack.packAppAssets: writes achievements/ships/upgrades/flags/
    camouflages/permoflages/skills/consumables under output_path."""
    # ACHIEVEMENTS
    _copy_files(
        os.path.join(gui_path, 'achievements'),
        os.path.join(output_path, 'achievements'),
        transform=lambda n: n.replace('icon_achievement_', ''),
        keep=lambda n: n not in ('icon_achievement.png', 'placeholder.png') and '_des.png' not in n,
    )

    # SHIPS
    _copy_files(os.path.join(gui_path, 'ship_previews'), os.path.join(output_path, 'ships'))

    # UPGRADES
    _copy_files(
        os.path.join(gui_path, 'modernization_icons'),
        os.path.join(output_path, 'upgrades'),
        transform=lambda n: n.replace('icon_modernization_', ''),
    )

    # FLAGS
    _copy_files(
        os.path.join(gui_path, 'signal_flags'),
        os.path.join(output_path, 'flags'),
        keep=lambda n: '_des.png' not in n,
    )

    # CAMOUFLAGES
    _copy_files(
        os.path.join(gui_path, 'exteriors', 'camouflages'),
        os.path.join(output_path, 'camouflages'),
        keep=lambda n: n.startswith('PCEC') and '_des.png' not in n,
    )

    # PERMOFLAGES
    _copy_files(
        os.path.join(gui_path, 'exteriors', 'permoflages'),
        os.path.join(output_path, 'permoflages'),
        keep=lambda n: '_des.png' not in n,
    )

    # COMMANDER SKILLS
    _copy_files(
        os.path.join(gui_path, 'crew_commander', 'skills'),
        os.path.join(output_path, 'skills'),
        transform=lambda n: ''.join([x.title() for x in n.split('_')]).replace('.Png', '.png'),
    )

    # CONSUMABLES
    _copy_files(
        os.path.join(gui_path, 'consumables'),
        os.path.join(output_path, 'consumables'),
        transform=lambda n: n.replace('consumable_', ''),
        keep=lambda n: n.startswith('consumable_') and '_empty.png' not in n and 'undefined.png' not in n,
    )

    root = pathlib.Path(output_path)
    size = sum(f.stat().st_size for f in root.glob('**/*') if f.is_file()) / 1024 / 1024
    print("done packing assets, size: {:.2f} MB".format(size))
