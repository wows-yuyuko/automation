"""Project wowsinfo.json down to the fields wows-replay-wg's WowsInfo parses."""

import json
import os


def _ships(src):
    out = {}
    for ship_id, ship in (src or {}).items():
        slots = []
        for slot in ship.get("consumables") or ():
            slots.append([{"name": entry.get("name"), "type": entry.get("type")}
                          for entry in (slot or ()) if isinstance(entry, dict)])
        out[ship_id] = {"type": ship.get("type"), "consumables": slots}
    return out


def _modernizations(src):
    out = {}
    for key, item in (src or {}).items():
        out[key] = {"id": item.get("id"), "name": item.get("name"), "icon": item.get("icon")}
    return out


def _abilities(src):
    out = {}
    for key, item in (src or {}).items():
        slots = {}
        for slot, info in (item.get("abilities") or {}).items():
            slots[slot] = {"logic": (info or {}).get("logic")}
        out[key] = {
            "nation": item.get("nation"),
            "name": item.get("name"),
            "id": item.get("id"),
            "icon": item.get("icon"),
            "filter": item.get("filter"),
            "type": item.get("type"),
            "abilities": slots,
        }
    return out


def _exteriors(src):
    out = {}
    for key, item in (src or {}).items():
        out[key] = {
            "id": item.get("id"),
            "type": item.get("type"),
            "icon": item.get("icon"),
            "name": item.get("name"),
        }
    return out


def _skills(src):
    out = {}
    for key, item in (src or {}).items():
        out[key] = {
            "skillType": item.get("skillType"),
            "name": item.get("name"),
            "description": item.get("description"),
        }
    return out


def _aircrafts(src):
    out = {}
    for key, item in (src or {}).items():
        out[key] = {
            "id": item.get("id"),
            "type": item.get("type"),
            "nation": item.get("nation"),
            "name": item.get("name"),
            "bombName": item.get("bombName"),
        }
    return out


def _projectiles(src):
    return {key: {"ammoType": item.get("ammoType")} for key, item in (src or {}).items()}


def project_wowsinfo(src):
    return {
        "version": src.get("version"),
        "ships": _ships(src.get("ships")),
        "modernizations": _modernizations(src.get("modernizations")),
        "abilities": _abilities(src.get("abilities")),
        "exteriors": _exteriors(src.get("exteriors")),
        "skills": _skills(src.get("skills")),
        "aircrafts": _aircrafts(src.get("aircrafts")),
        "projectiles": _projectiles(src.get("projectiles")),
    }


def build_replay_wowsinfo(src_path, dest_path):
    """Read full wowsinfo.json and write the replay-only projection to dest_path."""
    with open(src_path, "r", encoding="utf-8") as f:
        src = json.load(f)
    data = project_wowsinfo(src)
    parent = os.path.dirname(os.path.abspath(dest_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(dest_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    return {key: len(value) for key, value in data.items() if isinstance(value, dict)}
