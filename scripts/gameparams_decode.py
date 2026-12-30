"""Decode content/GameParams.data (reversed zlib pickle) into GameParams-0.json."""

import json
import pickle
import struct
import sys
import zlib
from types import ModuleType


class GameParams(ModuleType):
    class TypeInfo(object):
        pass

    class GPData(object):
        pass


sys.modules.setdefault('GameParams', GameParams('GameParams'))


class GPEncode(json.JSONEncoder):
    def default(self, o):
        try:
            for e in ('Cameras', 'DockCamera', 'damageDistribution', 'salvoParams'):
                o.__dict__.pop(e, o.__dict__)
            return o.__dict__
        except AttributeError:
            return {}


def read_raw(data_path):
    with open(data_path, 'rb') as f:
        gpd = f.read()
    gpd = struct.pack('B' * len(gpd), *gpd[::-1])
    gpd = zlib.decompress(gpd)
    return pickle.loads(gpd, encoding='latin1')


def decode_gameparams(data_path, out_path='GameParams-0.json'):
    gpd = read_raw(data_path)
    root = None
    if isinstance(gpd, (list, tuple)):
        for elem in gpd:
            if isinstance(elem, dict) and '' in elem and isinstance(elem[''], dict):
                root = elem['']
                break
    elif isinstance(gpd, dict) and '' in gpd and isinstance(gpd[''], dict):
        root = gpd['']
    if root is None:
        raise RuntimeError('top-level "" dict not found in {}'.format(data_path))
    cleaned = json.loads(json.dumps(root, cls=GPEncode, ensure_ascii=False))
    with open(out_path, 'w', encoding='latin1') as out:
        json.dump(cleaned, out, ensure_ascii=False, sort_keys=True, indent=4, separators=(',', ': '))


if __name__ == '__main__':
    decode_gameparams(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else 'GameParams-0.json')
    print('GameParams decoded')
