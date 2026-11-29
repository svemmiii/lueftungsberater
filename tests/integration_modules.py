"""Import a pure integration module and its relatives without importing HA."""
import importlib
from pathlib import Path
import sys
from types import ModuleType


def pure_module(name):
    package = "_isolated_lueftungsberater"
    if package not in sys.modules:
        module = ModuleType(package)
        module.__path__ = [str(Path(__file__).resolve().parents[1] / "custom_components/lueftungsberater")]
        sys.modules[package] = module
    return importlib.import_module(f"{package}.{name}")
