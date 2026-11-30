#!/usr/bin/env python3
"""Structural validator for the DeLorean Bedrock add-on."""
from pathlib import Path
import json
import sys

ROOT = Path(__file__).resolve().parents[1]
BP = ROOT / "behavior_pack"
RP = ROOT / "resource_pack"
errors = []
checked = 0
checked_png = set()


def check_png(path):
    if path in checked_png:
        return
    checked_png.add(path)
    if not path.exists():
        errors.append(f"Missing PNG texture: {path.relative_to(ROOT)}")
        return
    try:
        with path.open("rb") as image:
            header = image.read(24)
        if header[:8] != b"\x89PNG\r\n\x1a\n" or header[12:16] != b"IHDR":
            errors.append(f"Invalid PNG header: {path.relative_to(ROOT)}")
            return
        width = int.from_bytes(header[16:20], "big")
        height = int.from_bytes(header[20:24], "big")
        if width < 1 or height < 1:
            errors.append(f"Invalid PNG dimensions ({width}x{height}): {path.relative_to(ROOT)}")
    except Exception as exc:
        errors.append(f"Could not inspect PNG: {path.relative_to(ROOT)} ({exc})")


def load_json(path):
    global checked
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        checked += 1
        return data
    except Exception as exc:
        errors.append(f"Invalid or unreadable JSON: {path.relative_to(ROOT)} ({exc})")
        return None


for pack in (BP, RP):
    if not pack.is_dir():
        errors.append(f"Missing pack directory: {pack.relative_to(ROOT)}")
        continue
    manifest = pack / "manifest.json"
    if not manifest.exists():
        errors.append(f"Missing manifest: {manifest.relative_to(ROOT)}")
    else:
        load_json(manifest)
    for path in pack.rglob("*.json"):
        if path != manifest:
            load_json(path)

# Collect named animation/controller resources for cross-file checks.
animation_names = set()
for path in (RP / "animations").rglob("*.json") if (RP / "animations").is_dir() else ():
    data = load_json(path)
    if isinstance(data, dict):
        animation_names.update(data.get("animations", {}).keys())

controller_names = set()
controller_files = (RP / "animation_controllers").rglob("*.json") if (RP / "animation_controllers").is_dir() else ()
for path in controller_files:
    data = load_json(path)
    if isinstance(data, dict):
        names = list(data.get("animation_controllers", {}).keys())
        for name in names:
            if name in controller_names:
                errors.append(f"Duplicate animation controller identifier: {name}")
            controller_names.add(name)

# Verify the client entity's texture, geometry, animation aliases, and scripts.
client_entity_path = RP / "entity/delorean.entity.json"
client_entity = load_json(client_entity_path) if client_entity_path.exists() else None
if client_entity is None:
    errors.append(f"Missing client entity: {client_entity_path.relative_to(ROOT)}")
else:
    try:
        desc = client_entity["minecraft:client_entity"]["description"]
        for key, value in desc.get("textures", {}).items():
            texture_path = RP / (value + ".png")
            check_png(texture_path)

        geometry_id = desc.get("geometry", {}).get("default")
        geometry_path = RP / "models/entity/delorean.geo.json"
        if not geometry_path.exists():
            errors.append(f"Missing geometry file: {geometry_path.relative_to(ROOT)}")
        else:
            geometry = load_json(geometry_path)
            if geometry:
                for model in geometry.get("minecraft:geometry", []):
                    desc_model = model.get("description", {})
                    tw = desc_model.get("texture_width", 0)
                    th = desc_model.get("texture_height", 0)
                    for bone in model.get("bones", []):
                        for cube in bone.get("cubes", []):
                            uv = cube.get("uv")
                            if not isinstance(uv, dict):
                                errors.append(f"Cube in bone '{bone.get('name')}' does not use per-face UV mapping")
                                continue
                            for face, face_uv in uv.items():
                                pos = face_uv.get("uv", [])
                                size = face_uv.get("uv_size", [])
                                if len(pos) != 2 or len(size) != 2 or pos[0] < 0 or pos[1] < 0 or size[0] <= 0 or size[1] <= 0 or pos[0] + size[0] > tw or pos[1] + size[1] > th:
                                    errors.append(f"UV out of bounds on {bone.get('name')}.{face}")
            if geometry_id and geometry:
                identifiers = {
                    model.get("description", {}).get("identifier")
                    for model in geometry.get("minecraft:geometry", [])
                }
                if geometry_id not in identifiers:
                    errors.append(f"Client entity geometry '{geometry_id}' not found in {geometry_path.relative_to(ROOT)}")

        aliases = desc.get("animations", {})
        animate_list = desc.get("scripts", {}).get("animate", [])
        for alias in animate_list:
            resource = aliases.get(alias)
            if not resource:
                errors.append(f"scripts.animate references missing animation alias '{alias}'")
                continue
            if resource.startswith("controller.animation.") and resource not in controller_names:
                errors.append(f"Missing animation controller resource: {resource}")
            elif resource.startswith("animation.") and resource not in animation_names:
                errors.append(f"Missing animation resource: {resource}")

        # Controller states must use aliases declared by the client entity or valid resources.
        for controller_path in (RP / "animation_controllers").rglob("*.json") if (RP / "animation_controllers").is_dir() else ():
            controller_data = load_json(controller_path)
            for controller in controller_data.get("animation_controllers", {}).values() if isinstance(controller_data, dict) else ():
                for state in controller.get("states", {}).values():
                    for entry in state.get("animations", []):
                        animation_alias = entry if isinstance(entry, str) else next(iter(entry), None) if isinstance(entry, dict) else None
                        resource = aliases.get(animation_alias)
                        if resource is None and isinstance(animation_alias, str) and animation_alias.startswith(("animation.", "controller.animation.")):
                            resource = animation_alias
                        if resource is None:
                            errors.append(f"Unknown animation alias in controller state: {animation_alias}")
                        elif resource.startswith("animation.") and resource not in animation_names:
                            errors.append(f"Missing animation in controller state: {resource}")
                        elif resource.startswith("controller.animation.") and resource not in controller_names:
                            errors.append(f"Missing nested controller in controller state: {resource}")
    except Exception as exc:
        errors.append(f"Could not inspect client entity animation/geometry references: {exc}")

# Check all item-atlas texture paths.
atlas_path = RP / "textures/item_texture.json"
if atlas_path.exists():
    atlas = load_json(atlas_path)
    if isinstance(atlas, dict):
        for key, entry in atlas.get("texture_data", {}).items():
            value = entry.get("textures")
            candidates = value if isinstance(value, list) else [value]
            for candidate in candidates:
                if candidate:
                    check_png(RP / (candidate + ".png"))

print(f"JSON documents parsed: {checked}")
print(f"PNG textures checked: {len(checked_png)}")
if errors:
    print("Validation: FAILED")
    for error in errors:
        print(f"- {error}")
    sys.exit(1)
print("Validation: PASSED (JSON, PNG headers/dimensions, geometry, and animation-reference checks)")
