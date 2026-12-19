"""Verify old HA registries missing one specified optional entity per room.

Run with a private baseline tree, a directory with verified sources and the
expected missing unique-ID suffix. The original exact-equality check remains
the test for baselines with a complete registry.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile


def registry(folder: Path, entry_id: str) -> dict:
    """Keep the internal registry ID and disabled state as well as entity IDs."""
    raw = json.loads((folder / ".storage" / "core.entity_registry").read_bytes())
    return {
        item["unique_id"]: (
            item["id"], item["entity_id"], item["config_subentry_id"], item["disabled_by"]
        )
        for item in raw["data"]["entities"]
        if item.get("config_entry_id") == entry_id
    }


def check(before: Path, sources: Path, suffix: str) -> None:
    """Only the exact two declared disabled additions may differ."""
    script = Path(__file__).with_name("check_region_upgrade.py").resolve()
    after = script.parents[1]
    with tempfile.TemporaryDirectory() as name:
        folder = Path(name)
        snapshots = []
        for stage, tree in (("old", before), ("upgrade", after), ("restart", after)):
            link = folder / "custom_components"
            if link.is_symlink():
                link.unlink()
            link.symlink_to(tree / "custom_components")
            subprocess.run(
                [sys.executable, str(script), str(folder), str(sources), stage], check=True
            )
            state = json.loads((folder / f"{stage}.json").read_bytes())
            saved = registry(folder, state["entry"])
            assert sorted([entity, uid, room] for uid, (_, entity, room, _) in saved.items()) == state.pop("entities")
            snapshots.append((state, saved))
        (old, previous), (current, updated), restarted = snapshots
        assert (current, updated) == restarted
        assert old == current
        assert len(previous) == 18 and len(updated) == 20
        assert previous.items() <= updated.items()
        expected = {f"{room}_{suffix}": room for room in old["rooms"]}
        assert updated.keys() - previous.keys() == expected.keys()
        domain = "sensor" if suffix == "airing_status" else "binary_sensor"
        for uid, room in expected.items():
            _, entity, owner, disabled = updated[uid]
            assert entity.startswith(domain + ".") and owner == room
            assert disabled == "integration"
        print(f"PASS {before.name}: old 18 unchanged, two disabled {suffix}, restart identical")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("sources", type=Path)
    parser.add_argument("missing", choices=("airing_status", "ventilation_recommended"))
    args = parser.parse_args()
    check(args.baseline.resolve(), args.sources.resolve(), args.missing)
