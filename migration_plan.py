"""Plan entity-ID preservation without mutating HA registries or configuration."""
from dataclasses import dataclass
import re

# Same semantic entity and domain only. CO2 is absent from the native component.
_KEYS = {
    "heat": ("number", "heat_target"),
    "heater": ("switch", "heater"),
    "blow": ("switch", "boost"),
    "blow_time": ("number", "blow_time"),
    "display_brightness": ("number", "display_brightness"),
    "display_auto": ("switch", "display_auto"),
    "display_always_on": ("switch", "display_always"),
    "display_wakeup": ("switch", "display_wakeup"),
    "display_rotate": ("select", "display_orientation"),
    "damper": ("sensor", "damper"),
    "fan": ("fan", "fan"),
    "passive_air": ("switch", "passive"),
}
_ENTITY = re.compile(r"[a-z0-9_]+\.[a-z0-9_]+", re.ASCII)


@dataclass(frozen=True)
class Rename:
    domain: str
    native_unique_id: str
    current_id: str
    keep_id: str


@dataclass(frozen=True)
class Plan:
    renames: tuple[Rename, ...]
    unchanged: tuple[str, ...]
    unmapped_legacy: tuple[str, ...]
    blockers: tuple[str, ...]


def plan_entity_ids(*, topic, slug, legacy_rows, current_rows, legacy_device, native_device):
    """Use only the selected devices of a backup snapshot and a staged install.

    The return value is evidence for rehearsal, never a request to modify HA.
    An unmapped identity (e.g. CO2) must be reviewed separately, as must rules
    that reference device_id rather than entity_id. No guessed rename.
    """
    if not legacy_device or not native_device or legacy_device == native_device:
        raise ValueError("Provide two distinct device registry IDs")
    if not re.fullmatch(r"[a-z0-9_]{1,64}", slug) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", topic):
        raise ValueError("Invalid Vector topic or legacy slug")
    old = tuple(row for row in legacy_rows if row["device_id"] == legacy_device and row["platform"] == "mqtt")
    current = tuple(current_rows)
    selected = tuple(row for row in current if row["device_id"] == native_device and row["platform"] == "vakio_vector")
    owners = {}
    for row in current:
        entity_id = row["entity_id"]
        if entity_id in owners:
            raise ValueError(f"Duplicate current entity ID: {entity_id}")
        owners[entity_id] = row
    if len({r["unique_id"] for r in old}) != len(old) or len({r["unique_id"] for r in selected}) != len(selected):
        raise ValueError("Ambiguous Vector registry identities")
    native = {r["unique_id"]: r for r in selected}
    by_legacy = {f"{slug}_{suffix}": target for suffix, target in _KEYS.items()}
    renames, unchanged, unmapped, blockers = [], [], [], []
    if not old:
        blockers.append("No legacy MQTT entities found for the selected device")
    for row in old:
        keep_id = row["entity_id"]
        translation = by_legacy.get(row["unique_id"])
        if translation is None:
            unmapped.append(keep_id)
            continue
        domain, key = translation
        uid = f"{topic}:{key}"
        target = native.get(uid)
        if target is None:
            blockers.append(f"No native match for {keep_id}: {uid}")
            continue
        current_id = target["entity_id"]
        if any(not _ENTITY.fullmatch(e) or not e.startswith(domain + ".") for e in (keep_id, current_id)):
            blockers.append(f"Domain mismatch for {keep_id} and {current_id}")
        elif keep_id == current_id:
            unchanged.append(keep_id)
        elif keep_id in owners:
            blockers.append(f"Entity ID already in use: {keep_id}")
        else:
            renames.append(Rename(domain, uid, current_id, keep_id))
    return Plan(tuple(renames), tuple(unchanged), tuple(unmapped), tuple(blockers))
