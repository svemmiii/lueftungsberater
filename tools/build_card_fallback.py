"""Generate the small module needed before HA supplies the profile catalog."""
import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "custom_components/lueftungsberater"


def build():
    common = json.loads((ROOT / "translations/en.json").read_text(encoding="utf-8"))["common"]
    messages = {k[3:]: v for k, v in common.items() if k.startswith("ui_")}
    messages.update({"recommendation_" + k[4:]: v for k, v in common.items() if k.startswith("rec_")})
    return "// Generated from translations/en.json by tools/build_card_fallback.py.\nexport default " + json.dumps(messages, ensure_ascii=False, sort_keys=True, indent=2) + ";\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    dest = ROOT / "frontend/english.js"
    if args.check:
        if dest.read_text(encoding="utf-8") != build():
            raise SystemExit("Run python tools/build_card_fallback.py")
    else:
        dest.write_text(build(), encoding="utf-8")
