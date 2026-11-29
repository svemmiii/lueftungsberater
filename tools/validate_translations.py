"""Check all local catalogs against the English source and the card/flow code."""
from __future__ import annotations

import ast
import json
from pathlib import Path
import re
import sys
from string import Formatter

ROOT = Path(__file__).resolve().parents[1] / "custom_components/lueftungsberater"


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate key: {key}")
        result[key] = value
    return result


def leaves(tree, prefix=""):
    for key, val in tree.items():
        path = prefix + key
        if isinstance(val, dict):
            yield from leaves(val, path + ".")
        elif isinstance(val, str) and val.strip():
            yield path, val
        else:
            raise ValueError(f"Invalid text: {path}")


def fields(text):
    names = set()
    for _, name, spec, conversion in Formatter().parse(text):
        if name is not None:
            if not name.isidentifier() or spec or conversion:
                raise ValueError(f"Invalid placeholder: {name}")
            names.add(name)
    return names


def ui(key):
    return "ui_" + re.sub(r"[A-Z]", lambda m: "_" + m[0].lower(), key.replace(".", "_"))


def check(directory=ROOT):
    errors = []
    packs = {}
    for path in sorted((directory / "translations").glob("*.json")):
        try:
            language = path.stem.lower().replace("_", "-")
            if language in packs:
                raise ValueError("duplicate language")
            packs[language] = dict(leaves(json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)))
        except (ValueError, TypeError, AttributeError) as exc:
            errors.append(f"{path.name}: {exc}")
    ref = packs.get("en", {})
    for lang in sorted({"en", "de", "tr"} - packs.keys()):
        errors.append(f"{lang}.json: missing catalog")
    for lang, catalog in packs.items():
        for key in sorted(ref.keys() - catalog.keys()):
            errors.append(f"{lang}: missing {key}")
        for key in sorted(catalog.keys() - ref.keys()):
            errors.append(f"{lang}: obsolete {key}")
        for key in catalog.keys() & ref.keys():
            try:
                if fields(catalog[key]) != fields(ref[key]):
                    errors.append(f"{lang}: placeholder mismatch {key}")
            except ValueError as exc:
                errors.append(f"{lang}: {key}: {exc}")
    python_text = "\n".join(p.read_text(encoding="utf-8") for p in directory.glob("*.py"))
    card = (directory / "frontend/lueftungsberater-card.js").read_text(encoding="utf-8")
    used = set()
    for path in directory.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
                continue
            if node.func.id != "message" or len(node.args) < 2:
                continue
            key = node.args[1]
            if isinstance(key, ast.Constant) and isinstance(key.value, str):
                used.add(key.value)
                template = ref.get("common." + key.value)
                if template and fields(template) != {k.arg for k in node.keywords if k.arg != "fallback"}:
                    errors.append(f"{path.name}:{node.lineno}: incorrect arguments for {key.value}")
    for key in re.findall(r'''(?:lbT|lbHtml|lbPicker)\(\s*(?:(?:this\._hass|hass),\s*)?["']([\w.]+)["']\s*[,)]''', card):
        used.add("rec_" + key[15:] if key.startswith("recommendation.") else ui(key))
    for key in sorted(used):
        if "common." + key not in ref:
            errors.append(f"en: code references missing common.{key}")
    # Also find keys left in every language after a feature was removed.
    # Dynamic names are assembled from semantic IDs or table entries in the source.
    tokens = set(re.findall(r'''["']([a-zA-Z0-9][\w.]*)["']''', python_text + card))
    normalized = {ui(t)[3:] for t in tokens} | tokens
    for key in ref:
        if not key.startswith("common."):
            continue
        name = key[7:]
        if name == "duration_4_6":  # Historical remote decision code.
            continue
        # Weather severities and badge descriptions have two dynamic components.
        if re.fullmatch(r"reason_weather_(heavy_rain|continuous_rain)_(caution|danger)", name):
            continue
        if name.startswith("ui_warning_impact_") and name.endswith("_detail") and name[:-7] in {k[7:] for k in ref}:
            continue
        if name in used or name in tokens:
            continue
        parts = name.split("_")
        if not any("_".join(parts[i:]) in normalized for i in range(min(4, len(parts)))):
            errors.append(f"en: possibly unused {key}")
    # User-facing prose inside HTML must use catalog lookups. Ignore SVG/style/technical JS.
    for match in re.finditer(r">(\s*[A-ZÀ-ž][^<>${}\n]{7,})</(?:label|button|option|h[1-6]|strong|span)>", card):
        errors.append(f"card: untranslated HTML text {match[1]!r}")
    return errors


if __name__ == "__main__":
    problems = check()
    for problem in problems:
        print(problem, file=sys.stderr)
    if problems:
        raise SystemExit(1)
    print("All language packs, named placeholders and referenced keys checked.")
