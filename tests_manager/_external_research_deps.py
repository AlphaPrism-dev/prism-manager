"""Shared hermetic stubs for optional prism-research companion modules in tests_manager."""
from __future__ import annotations

import hashlib
import importlib.machinery
import importlib.util
from pathlib import Path
import sys
import types

REPO_ROOT = Path(__file__).resolve().parents[1]

_CACHED_RESULT: bool | None = None


def _stub_module(name: str) -> types.ModuleType:
    mod = types.ModuleType(name)
    mod.__spec__ = importlib.machinery.ModuleSpec(name, loader=None)
    sys.modules[name] = mod
    return mod


def ensure_external_research_deps() -> bool:
    """Return True when real prism-research companion modules are importable.

    When running inside a standalone prism-manager checkout without prism-research
    on PYTHONPATH, install minimal in-memory stubs for the five external modules
    imported at module load time so unit tests remain self-contained and hermetic.
    The result is cached so every test module shares the same real-or-stub setup.
    """
    global _CACHED_RESULT
    if _CACHED_RESULT is not None:
        return _CACHED_RESULT

    real_available = all(
        importlib.util.find_spec(name) is not None
        for name in (
            "project_paths",
            "tools.camera_transport",
            "tools.research.elf_metadata_identity",
            "tools.research.jiritsu_ram_install",
            "tools.research.package_mlv2_sd",
        )
    )
    if real_available:
        _CACHED_RESULT = True
        return True

    if "project_paths" not in sys.modules and importlib.util.find_spec("project_paths") is None:
        mod = _stub_module("project_paths")
        mod.PROJECT_ROOT = REPO_ROOT  # type: ignore[attr-defined]

    if "tools.camera_transport" not in sys.modules:
        mod = _stub_module("tools.camera_transport")
        mod.push_atomic = lambda *args, **kwargs: None  # type: ignore[attr-defined]
        mod.remote_sha256 = lambda *args, **kwargs: ""  # type: ignore[attr-defined]
        mod.timed_step = lambda *args, **kwargs: None  # type: ignore[attr-defined]
        mod.verify_live_v2_shim = lambda *args, **kwargs: True  # type: ignore[attr-defined]

    if "tools.research.elf_metadata_identity" not in sys.modules:
        mod = _stub_module("tools.research.elf_metadata_identity")

        def _normalize_elf_metadata(data: bytes) -> dict[str, object]:
            return {
                "valid": len(data) >= 4 and data[:4] == b"\x7fELF",
                "normalized_sha256": hashlib.sha256(data).hexdigest(),
                "reason": None,
            }

        def _compare_metadata_only(actual: bytes, reference: bytes) -> dict[str, object]:
            a_sha = hashlib.sha256(actual).hexdigest()
            r_sha = hashlib.sha256(reference).hexdigest()
            return {
                "equivalent": a_sha == r_sha,
                "normalized_camera_sha256": a_sha,
                "normalized_expected_sha256": r_sha,
                "reason": None if a_sha == r_sha else "sha256 mismatch",
            }

        mod.normalize_elf_metadata = _normalize_elf_metadata  # type: ignore[attr-defined]
        mod.compare_metadata_only = _compare_metadata_only  # type: ignore[attr-defined]

    if "tools.research.jiritsu_ram_install" not in sys.modules:
        mod = _stub_module("tools.research.jiritsu_ram_install")
        # Mirror current prism-research main (pre-#1725) rather than faking ilce_7rm4 readiness.
        mod.JIRITSU_RAM_TARGETS = {  # type: ignore[attr-defined]
            "ilce_7c_203": object(),
            "ilce_7m3": object(),
            "ilce_7rm4a": object(),
        }

    if "tools.research.package_mlv2_sd" not in sys.modules:
        mod = _stub_module("tools.research.package_mlv2_sd")

        def _stub_build_mlv2_sd_package(*args, **kwargs):
            raise ValueError("Unsupported SD package target (companion prism-research#1725 not present)")

        mod.build_mlv2_sd_package = _stub_build_mlv2_sd_package  # type: ignore[attr-defined]

    _CACHED_RESULT = False
    return False
