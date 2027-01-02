"""Hermetic unit and cross-repo integration tests for ILCE-7RM4 FW 1.20 support."""
from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
import re
import struct
import sys
import tarfile
import tempfile
import types
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _ensure_external_research_deps() -> bool:
    """Return True when real prism-research companion modules are importable.

    When running inside a standalone prism-manager checkout without prism-research
    on PYTHONPATH, install minimal in-memory stubs for the four external modules
    imported at module load time so unit tests remain self-contained and hermetic.
    """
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
        return True

    if "project_paths" not in sys.modules and importlib.util.find_spec("project_paths") is None:
        mod = types.ModuleType("project_paths")
        mod.PROJECT_ROOT = REPO_ROOT  # type: ignore[attr-defined]
        sys.modules["project_paths"] = mod

    if "tools.camera_transport" not in sys.modules:
        mod = types.ModuleType("tools.camera_transport")
        mod.push_atomic = lambda *args, **kwargs: None  # type: ignore[attr-defined]
        mod.remote_sha256 = lambda *args, **kwargs: ""  # type: ignore[attr-defined]
        mod.timed_step = lambda *args, **kwargs: None  # type: ignore[attr-defined]
        mod.verify_live_v2_shim = lambda *args, **kwargs: True  # type: ignore[attr-defined]
        sys.modules["tools.camera_transport"] = mod

    if "tools.research.elf_metadata_identity" not in sys.modules:
        mod = types.ModuleType("tools.research.elf_metadata_identity")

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
        sys.modules["tools.research.elf_metadata_identity"] = mod

    if "tools.research.jiritsu_ram_install" not in sys.modules:
        mod = types.ModuleType("tools.research.jiritsu_ram_install")
        # Mirror current prism-research main (pre-#1725) rather than faking ilce_7rm4 readiness.
        mod.JIRITSU_RAM_TARGETS = {  # type: ignore[attr-defined]
            "ilce_7c_203": object(),
            "ilce_7m3": object(),
            "ilce_7rm4a": object(),
        }
        sys.modules["tools.research.jiritsu_ram_install"] = mod

    if "tools.research.package_mlv2_sd" not in sys.modules:
        mod = types.ModuleType("tools.research.package_mlv2_sd")

        def _stub_build_mlv2_sd_package(*args, **kwargs):
            raise ValueError("Unsupported SD package target (companion prism-research#1725 not present)")

        mod.build_mlv2_sd_package = _stub_build_mlv2_sd_package  # type: ignore[attr-defined]
        sys.modules["tools.research.package_mlv2_sd"] = mod

    return False


HAS_REAL_PRISM_RESEARCH = _ensure_external_research_deps()

from src.a6400.mod_manager import camera_service  # noqa: E402
from src.a6400.mod_manager.camera_service import (  # noqa: E402
    REF_TESTCMD_BASE,
    REF_VIEW_BASE,
    TARGET_MLV2_LAYOUTS,
    CameraService,
    _SUBBUILD_BY_ORIL,
    _SUBBUILD_BY_VERSION_TXT,
    _resolve_jiritsu_libjit,
    classify_camera_subbuild,
)

HAS_COMPANION_PRISM_RESEARCH_1725 = HAS_REAL_PRISM_RESEARCH and (
    "ilce_7rm4" in camera_service.JIRITSU_RAM_TARGETS
)
from src.a6400.mod_manager.catalog import (  # noqa: E402
    BUILTIN_RUNTIME_MODS_ILCE7RM4,
    SUPPORTED_CATALOG_TARGETS,
    _normalize_catalog_target,
    build_catalog,
)
from src.a6400.mod_manager.smod import SMOD_MAGIC, fnv1a_32  # noqa: E402
from src.a6400.mod_manager.tools_bundle import (  # noqa: E402
    SUPPORTED_MLV2_TARGETS,
    resolve_mlv2_build,
    validate_mlv2_build,
)
from src.a6400.targets.usb_debugger_compat import (  # noqa: E402
    USB_DEBUGGER_TARGETS,
    find_debugger_target_by_model,
    get_debugger_target,
    list_debugger_targets,
    verify_camera_debugger_compatibility,
)
import tools.mod_manager_gui as gui  # noqa: E402

EXPECTED_ILCE_7RM4_ALIASES: tuple[str, ...] = (
    "ilce_7rm4",
    "a7rm4",
    "a7r4",
    "ilce_7rm4_120",
)

EXPECTED_ILCE_7RM4_MOD_IDS: frozenset[str] = frozenset(
    {
        "mods_tab_look",
        "menu_touch_full",
        "rear_lcd_60fps",
        "silent_shutter_unlock",
        "film_post",
        "slog3_ext",
        "bitrate_boost",
        "arrivederci",
        "movie_nr",
        "cine422",
        "dcv_soft",
        "still_detail",
        "factory_color_reset",
        "wifisync",
    }
)


def _make_minimal_arm_elf32(total_size: int) -> bytes:
    """Create a minimal valid ELF32 little-endian EM_ARM buffer of ``total_size`` bytes."""
    e_ident = b"\x7fELF\x01\x01\x01" + b"\x00" * 9
    ehdr = struct.pack(
        "<16sHHIIIIIHHHHHH",
        e_ident,
        1,   # ET_REL
        40,  # EM_ARM
        1,   # EV_CURRENT
        0,   # e_entry
        0,   # e_phoff
        0,   # e_shoff
        0,   # e_flags
        52,  # e_ehsize
        0,   # e_phentsize
        0,   # e_phnum
        40,  # e_shentsize
        0,   # e_shnum
        0,   # e_shstrndx
    )
    return ehdr.ljust(total_size, b"\x00")


def _make_synthetic_smod_v2(name: str = "TestMod") -> bytes:
    """Create a minimal valid SMOD v2 binary with zero firmware bytes."""
    code = b"\x00\xbf\x70\x47" * 4  # Thumb NOP / BX LR filler (16 B, 4-byte aligned)
    raw_name = name.encode("ascii")[:31].ljust(32, b"\x00")
    header = struct.pack(
        "<III32s6I",
        SMOD_MAGIC,
        2,
        0,
        raw_name,
        len(code),
        fnv1a_32(code),
        0,
        0,
        0,
        0,
    )
    return header + code


def _create_fake_mlv2_dir(
    build_dir: Path,
    *,
    target: str = "ilce_7rm4",
    shim_addr: int = 0x05662A00,
    shim_len: int = 256,
) -> Path:
    """Create a hermetic MLv2 build directory passing validate_mlv2_build."""
    build_dir.mkdir(parents=True, exist_ok=True)
    core_bytes = b"MLCR" + b"\x02\x00\x00\x00" + b"oril_id\x00" + b"\x11" * 32
    entries = (shim_addr + 0x19, shim_addr + 0x69, shim_addr + 0x79)
    req_bytes = struct.pack("<4I3I", 0x5132484D, 2, shim_addr, shim_len, *entries) + b"\x00" * 16
    guard_bytes = b"\x7fELF" + b"\x33" * 32

    (build_dir / "core.bin").write_bytes(core_bytes)
    (build_dir / "mlv2.req").write_bytes(req_bytes)
    (build_dir / "mlv2_guard_arm").write_bytes(guard_bytes)
    (build_dir / "build.json").write_text(
        json.dumps(
            {
                "target": target,
                "core": {"sha256": hashlib.sha256(core_bytes).hexdigest()},
                "request": {"sha256": hashlib.sha256(req_bytes).hexdigest()},
            }
        ),
        encoding="utf-8",
    )
    return build_dir


class _FakeJiritsuTransport:
    """Hermetic CameraTransport double for ILCE-7RM4 MSC/Jiritsu RAM tests."""

    def __init__(
        self,
        *,
        msc_identity: dict[str, str] | None,
        jiritsu_calls: list[dict[str, object]],
    ) -> None:
        self._msc_identity = msc_identity
        self._jiritsu_calls = jiritsu_calls

    def detect_msc_identity(self) -> dict[str, str]:
        if self._msc_identity is None:
            raise RuntimeError("No MSC camera attached")
        return dict(self._msc_identity)

    def debugger_session(self):
        raise RuntimeError("Native debugger not active in MSC mode")

    def run_jiritsu_ram_install(
        self,
        *,
        target_id: str,
        archive_path: Path,
        libjit_path: Path,
        output_path: Path,
        poll_receipt: bool = True,
    ) -> dict[str, object]:
        self._jiritsu_calls.append(
            {
                "target_id": target_id,
                "archive_path": archive_path,
                "libjit_path": libjit_path,
                "poll_receipt": poll_receipt,
            }
        )
        receipt = {
            "execution": {
                "receipt_status": {"state": "ok", "marker": "A7RM4_RAM_USB_DONE"},
            }
        }
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(receipt), encoding="utf-8")
        return receipt


class TestIlce7rm4Catalog(unittest.TestCase):
    def test_supported_catalog_targets_and_scope_parity(self) -> None:
        self.assertIn("ilce_7rm4", SUPPORTED_CATALOG_TARGETS)
        self.assertNotIn("ilce_7rm4a", SUPPORTED_CATALOG_TARGETS)

    def test_build_catalog_ilce_7rm4_metadata_and_upstream_mods(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cat = build_catalog(root=tmp_path, data_dir=tmp_path / "data", bundle_dir=tmp_path, target_id="ilce_7rm4")
            self.assertEqual(cat["target_id"], "ilce_7rm4")
            self.assertEqual(cat["target_model"], "ILCE-7RM4")
            self.assertEqual(cat["firmware_version"], "1.20")
            self.assertFalse(cat["pmca_supported"])
            self.assertIn("ilce_7rm4", cat["supported_targets"])
            self.assertNotIn("ilce_7rm4a", cat["supported_targets"])

            by_id = {m["id"]: m for m in cat["runtime_mods"]}
            self.assertEqual(set(by_id), EXPECTED_ILCE_7RM4_MOD_IDS)
            self.assertEqual(len(BUILTIN_RUNTIME_MODS_ILCE7RM4), len(EXPECTED_ILCE_7RM4_MOD_IDS))
            for mod_id, entry in by_id.items():
                self.assertFalse(entry["available"], f"{mod_id} should be unavailable in empty temp root")

    def test_build_catalog_ilce_7rm4_resolves_target_scoped_smod_and_isolates_a6400(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            # Place a valid SMOD v2 under mods/ilce_7rm4/ and an unrelated a6400 binary at flat path.
            target_dir = tmp_path / "mods" / "ilce_7rm4"
            target_dir.mkdir(parents=True)
            (target_dir / "ModsTabLook.mod").write_bytes(_make_synthetic_smod_v2("ModsTabLook"))

            flat_a6400 = tmp_path / "mods" / "menu_touch_full"
            flat_a6400.mkdir(parents=True)
            (flat_a6400 / "MenuTouchFull.mod").write_bytes(_make_synthetic_smod_v2("MenuTouchFull"))

            flat_ws = tmp_path / "mods" / "wifisync"
            flat_ws.mkdir(parents=True)
            (flat_ws / "WiFiSync.mod").write_bytes(_make_synthetic_smod_v2("WiFiSync"))

            cat = build_catalog(root=tmp_path, data_dir=tmp_path / "data", bundle_dir=tmp_path, target_id="ilce_7rm4")
            by_id = {m["id"]: m for m in cat["runtime_mods"]}
            self.assertTrue(by_id["mods_tab_look"]["available"])
            self.assertTrue(by_id["mods_tab_look"]["default_enabled"])
            self.assertEqual(by_id["mods_tab_look"]["smod"]["version"], 2)
            # Target-specific ILCE-7RM4 catalog must NOT pick up flat a6400 MenuTouchFull.mod or legacy flat WiFiSync.mod.
            self.assertFalse(by_id["menu_touch_full"]["available"])
            self.assertFalse(by_id["wifisync"]["available"])

    def test_build_catalog_rejects_unregistered_ilce_7rm4a(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            with self.assertRaises(ValueError):
                build_catalog(root=tmp_path, data_dir=tmp_path / "data", bundle_dir=tmp_path, target_id="ilce_7rm4a")

    def test_normalize_catalog_target_aliases_and_a7riv_non_collision(self) -> None:
        for alias in (*EXPECTED_ILCE_7RM4_ALIASES, "ILCE-7RM4", "ILCE-7RM4-120"):
            self.assertEqual(_normalize_catalog_target(alias), "ilce_7rm4", alias)

        # Must never map a7riv (owned by ilce_7rm4a in prism-research) to ilce_7rm4.
        self.assertNotEqual(_normalize_catalog_target("a7riv"), "ilce_7rm4")
        self.assertEqual(_normalize_catalog_target("a7riv"), "a7riv")
        self.assertNotIn(_normalize_catalog_target("a7riv"), SUPPORTED_CATALOG_TARGETS)
        self.assertNotEqual(_normalize_catalog_target("ilce_7rm4a"), "ilce_7rm4")


class TestIlce7rm4ToolsBundle(unittest.TestCase):
    def test_supported_mlv2_targets_and_scope_parity(self) -> None:
        self.assertIn("ilce_7rm4", SUPPORTED_MLV2_TARGETS)
        self.assertNotIn("ilce_7rm4a", SUPPORTED_MLV2_TARGETS)

    def test_validate_mlv2_build_aliases_and_non_collision(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            for idx, alias in enumerate((*EXPECTED_ILCE_7RM4_ALIASES, "ILCE-7RM4", "ILCE-7RM4-120")):
                bdir = _create_fake_mlv2_dir(tmp_path / f"ok_{idx}", target=alias)
                verified = validate_mlv2_build(bdir)
                self.assertEqual(verified["target_id"], "ilce_7rm4", alias)
                self.assertTrue(verified["available"])

            for bad_alias in ("a7riv", "ilce_7rm4a", "a7rm4a", "a7riva", "ilce_7rm4a_113"):
                bdir = _create_fake_mlv2_dir(tmp_path / f"bad_{bad_alias}", target=bad_alias)
                with self.assertRaises(ValueError, msg=f"{bad_alias} must be rejected"):
                    validate_mlv2_build(bdir)

    def test_validate_mlv2_build_shim_range_enforcement(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ok_dir = _create_fake_mlv2_dir(tmp_path / "ok", target="ilce_7rm4", shim_addr=0x05662800)
            verified = validate_mlv2_build(ok_dir)
            self.assertEqual(verified["target_id"], "ilce_7rm4")
            self.assertEqual(verified["shim_addr"], 0x05662800)

            bad_dir = _create_fake_mlv2_dir(tmp_path / "bad_range", target="ilce_7rm4", shim_addr=0x05D76790)
            with self.assertRaises(ValueError) as ctx:
                validate_mlv2_build(bad_dir)
            self.assertIn("0x05662000..0x05663000", str(ctx.exception))

    def test_resolve_mlv2_build_bundled_and_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundled = _create_fake_mlv2_dir(tmp_path / "bundled_tools" / "mlv2_ilce_7rm4", target="ilce_7rm4")
            res = resolve_mlv2_build(
                root=tmp_path,
                data_dir=tmp_path / "data",
                bundle_dir=tmp_path,
                target_id="ilce_7rm4",
            )
            self.assertTrue(res["available"])
            self.assertEqual(res["target_id"], "ilce_7rm4")
            self.assertEqual(res["source"], "bundled")
            self.assertEqual(Path(str(res["path"])), bundled)

            mismatch = resolve_mlv2_build(
                override_dir=bundled,
                root=tmp_path,
                data_dir=tmp_path / "data",
                bundle_dir=tmp_path,
                target_id="ilce_6400",
            )
            self.assertFalse(mismatch["available"])

            with self.assertRaises(ValueError):
                resolve_mlv2_build(
                    root=tmp_path,
                    data_dir=tmp_path / "data",
                    bundle_dir=tmp_path,
                    target_id="ilce_7rm4a",
                )


class TestIlce7rm4DebuggerCompat(unittest.TestCase):
    def test_usb_debugger_compat_resolves_from_prism_manager(self) -> None:
        from src.a6400.targets import usb_debugger_compat

        expected = (REPO_ROOT / "src" / "a6400" / "targets" / "usb_debugger_compat.py").resolve()
        self.assertEqual(Path(usb_debugger_compat.__file__).resolve(), expected)

    @unittest.skipUnless(
        importlib.util.find_spec("src.a6400.targets.profile") is not None,
        "prism-research companion repository not on PYTHONPATH",
    )
    def test_targets_package_preserves_prism_research_exports(self) -> None:
        from src.a6400.targets import ILCE_6400, get_profile, list_profiles

        self.assertEqual(get_profile("ilce_6400").target_id, "ilce_6400")
        self.assertEqual(ILCE_6400.target_id, "ilce_6400")
        self.assertTrue(any(p.target_id == "ilce_6400" for p in list_profiles()))

    def test_registry_aliases_and_model_lookup(self) -> None:
        targets = list_debugger_targets()
        self.assertIn("ilce_7rm4", targets)
        self.assertNotIn("ilce_7rm4a", targets)
        self.assertIn("ilce_7rm4", USB_DEBUGGER_TARGETS)

        for alias in (*EXPECTED_ILCE_7RM4_ALIASES, "ILCE-7RM4", "ILCE-7RM4-120"):
            self.assertEqual(get_debugger_target(alias).target_id, "ilce_7rm4", alias)

        for rejected in ("a7riv", "ilce_7rm4a", "a7rm4a", "a7riva"):
            with self.assertRaises(KeyError, msg=f"{rejected} must not resolve"):
                get_debugger_target(rejected)

        spec = find_debugger_target_by_model("ILCE-7RM4", "1.20")
        self.assertIsNotNone(spec)
        assert spec is not None
        self.assertEqual(spec.target_id, "ilce_7rm4")
        self.assertEqual(spec.model_name, "ILCE-7RM4")
        self.assertEqual(spec.firmware_versions, ("1.20",))
        self.assertEqual(spec.qualification, "reference")
        self.assertEqual(spec.bootstrap_mode, "jiritsu_ram_only")
        self.assertIn("prism-research#1725", spec.notes)
        self.assertIn("docs/evidence/external-ilce7rm4-120-jiritsu-ram/README.md", spec.notes)

        self.assertIsNone(find_debugger_target_by_model("ILCE-7RM4A", "1.13"))

    def test_fail_closed_unverified_digests(self) -> None:
        from unittest import mock

        spec = get_debugger_target("ilce_7rm4")
        self.assertEqual(spec.usb_extcmd_normalized_sha256, "unverified")
        self.assertEqual(spec.libusbcmd_sha256, "unverified")
        self.assertEqual(spec.usb_extcmd_exact_sha256s, ())

        fake_ko = _make_minimal_arm_elf32(spec.usb_extcmd_size)
        fake_lib = _make_minimal_arm_elf32(spec.libusbcmd_size)

        # Even if ELF metadata normalization succeeds and returns a valid SHA-256,
        # the "unverified" sentinels must fail closed.
        valid_norm = {
            "valid": True,
            "normalized_sha256": hashlib.sha256(fake_ko).hexdigest(),
            "reason": None,
        }
        with mock.patch(
            "src.a6400.targets.usb_debugger_compat.normalize_elf_metadata",
            return_value=valid_norm,
        ):
            res = verify_camera_debugger_compatibility(spec, fake_ko, fake_lib, reference_ko=None)
        self.assertFalse(res["compatible"])
        self.assertFalse(res["libusbcmd_match"])
        self.assertFalse(res["usb_extcmd_match"])
        self.assertTrue(res["reason"])

        if importlib.util.find_spec("elftools") is not None:
            res_real = verify_camera_debugger_compatibility(spec, fake_ko, fake_lib, reference_ko=None)
            self.assertFalse(res_real["compatible"])
            self.assertFalse(res_real["libusbcmd_match"])
            self.assertFalse(res_real["usb_extcmd_match"])
            self.assertEqual(res_real["ko_comparison"]["normalized_camera_sha256"], hashlib.sha256(fake_ko).hexdigest())

    def test_malformed_elf_fails_closed_without_raising(self) -> None:
        from unittest import mock

        spec = get_debugger_target("ilce_7rm4")
        malformed_ko = b"\x7fELF" + b"\x00" * (spec.usb_extcmd_size - 4)
        fake_lib = _make_minimal_arm_elf32(spec.libusbcmd_size)

        # Must fail closed with "invalid ELF" on ELF parser / format errors.
        with mock.patch(
            "src.a6400.targets.usb_debugger_compat.normalize_elf_metadata",
            side_effect=ValueError("Invalid EI_CLASS"),
        ):
            res = verify_camera_debugger_compatibility(spec, malformed_ko, fake_lib, reference_ko=None)
        self.assertFalse(res["compatible"])
        self.assertFalse(res["usb_extcmd_match"])
        self.assertIn("invalid ELF", str(res["reason"]))
        self.assertNotIn("unexpected metadata verification error", str(res["reason"]))

        if HAS_REAL_PRISM_RESEARCH and importlib.util.find_spec("elftools") is not None:
            res_real = verify_camera_debugger_compatibility(spec, malformed_ko, fake_lib, reference_ko=None)
            self.assertFalse(res_real["compatible"])
            self.assertFalse(res_real["usb_extcmd_match"])
            self.assertIn("invalid ELF", str(res_real["reason"]))
            self.assertNotIn("unexpected metadata verification error", str(res_real["reason"]))

        # Unexpected runtime/programming errors must still fail closed, but keep a distinct reason.
        with mock.patch(
            "src.a6400.targets.usb_debugger_compat.normalize_elf_metadata",
            side_effect=RuntimeError("sentinel bug"),
        ):
            res_bug = verify_camera_debugger_compatibility(spec, malformed_ko, fake_lib, reference_ko=None)
        self.assertFalse(res_bug["compatible"])
        self.assertFalse(res_bug["usb_extcmd_match"])
        self.assertIn("unexpected metadata verification error (RuntimeError: sentinel bug)", str(res_bug["reason"]))
        self.assertNotIn("invalid ELF", str(res_bug["reason"]))

        with mock.patch(
            "src.a6400.targets.usb_debugger_compat.compare_metadata_only",
            side_effect=RuntimeError("ref bug"),
        ):
            res_ref_bug = verify_camera_debugger_compatibility(
                spec, malformed_ko, fake_lib, reference_ko=fake_lib
            )
        self.assertFalse(res_ref_bug["compatible"])
        self.assertFalse(res_ref_bug["usb_extcmd_match"])
        self.assertIn("unexpected metadata verification error (RuntimeError: ref bug)", str(res_ref_bug["reason"]))
        self.assertNotIn("invalid ELF", str(res_ref_bug["reason"]))


class TestIlce7rm4CameraService(unittest.TestCase):
    def test_target_mlv2_layout_offsets(self) -> None:
        layout = TARGET_MLV2_LAYOUTS["ilce_7rm4"]
        self.assertEqual(layout["ref_view_base"], REF_VIEW_BASE)
        self.assertEqual(layout["ref_testcmd_base"], REF_TESTCMD_BASE)
        self.assertEqual(layout["hooks"]["set_root"], (REF_VIEW_BASE + 0x6D7AB4, 16))
        self.assertEqual(layout["hooks"]["refresh"], (REF_VIEW_BASE + 0x6D7EF8, 16))
        self.assertEqual(layout["hooks"]["open_item"], (REF_VIEW_BASE + 0x6D84BC, 12))

    def test_subbuild_detection_by_version_txt_and_oril(self) -> None:
        self.assertIn("39110_04.2020071501", _SUBBUILD_BY_VERSION_TXT)
        self.assertNotIn("39103_07.2026013101", _SUBBUILD_BY_VERSION_TXT)
        self.assertIn(0x6458D180, _SUBBUILD_BY_ORIL)

        by_ver = classify_camera_subbuild("39110_04.2020071501\n", None, model_name="ILCE-7RM4", target_id="ilce_7rm4")
        self.assertEqual(by_ver["subbuild_id"], "1.20")
        self.assertEqual(by_ver["subbuild_label"], "ILCE-7RM4 FW 1.20")
        self.assertEqual(by_ver["resolved_target_id"], "ilce_7rm4")
        self.assertEqual(by_ver["version_txt"], "39110_04.2020071501")

        by_oril = classify_camera_subbuild(None, 0x6458D180, model_name="ILCE-7RM4", target_id="ilce_7rm4")
        self.assertEqual(by_oril["subbuild_id"], "1.20")
        self.assertEqual(by_oril["subbuild_label"], "ILCE-7RM4 FW 1.20")
        self.assertEqual(by_oril["resolved_target_id"], "ilce_7rm4")
        self.assertEqual(by_oril["oril_id_hex"], "6458d180")

    def test_resolve_jiritsu_libjit_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mlv2_dir = root / "mlv2"
            mlv2_dir.mkdir(parents=True)

            self.assertIsNone(_resolve_jiritsu_libjit(root, mlv2_dir, "ilce_7rm4"))

            # Fallback artifacts/tests/mlv2-ilce7rm4-ram-usb/libJit.so
            usb_dir = root / "artifacts" / "tests" / "mlv2-ilce7rm4-ram-usb"
            usb_dir.mkdir(parents=True)
            usb_libjit = usb_dir / "libJit.so"
            usb_libjit.write_bytes(b"\x7fELF" + b"\x00" * 64)
            self.assertEqual(_resolve_jiritsu_libjit(root, mlv2_dir, "ilce_7rm4"), usb_libjit)

            # Scope parity: ilce_7rm4a ram-usb fallback is not registered.
            usb_4a = root / "artifacts" / "tests" / "mlv2-ilce7rm4a-ram-usb"
            usb_4a.mkdir(parents=True)
            (usb_4a / "libJit.so").write_bytes(b"\x7fELF" + b"\x00" * 64)
            self.assertIsNone(_resolve_jiritsu_libjit(root, mlv2_dir, "ilce_7rm4a"))

            # Higher-priority mlv2_dir/libJit.so wins over artifacts fallback.
            direct_libjit = mlv2_dir / "libJit.so"
            direct_libjit.write_bytes(b"\x7fELF" + b"\x11" * 64)
            self.assertEqual(_resolve_jiritsu_libjit(root, mlv2_dir, "ilce_7rm4"), direct_libjit)

    def test_detect_camera_fails_closed_when_jiritsu_target_unregistered(self) -> None:
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bdir = _create_fake_mlv2_dir(tmp_path / "mlv2_ilce_7rm4", target="ilce_7rm4")
            mlv2_status = validate_mlv2_build(bdir)
            transport = _FakeJiritsuTransport(
                msc_identity={"model_name": "ILCE-7RM4", "firmware_version": "1.20", "model_code": "ILCE-7RM4"},
                jiritsu_calls=[],
            )
            svc = CameraService(root=tmp_path, data_dir=tmp_path / "data", transport=transport)
            without_7rm4 = {k: v for k, v in camera_service.JIRITSU_RAM_TARGETS.items() if k != "ilce_7rm4"}
            with mock.patch.object(camera_service, "JIRITSU_RAM_TARGETS", without_7rm4):
                cam = svc.detect_camera(mlv2_status=mlv2_status)
            self.assertEqual(cam["state"], "msc_blocked")
            self.assertEqual(cam["bootstrap_mode"], "jiritsu_ram_only")

            cat = build_catalog(root=tmp_path, data_dir=tmp_path / "data", bundle_dir=tmp_path, target_id="ilce_7rm4")
            plan = svc.plan_install({"runtime_mods": {}, "pmca_tweaks": {}}, cat, cam, mlv2_status)
            self.assertTrue(plan["blocking_errors"])

    def test_detect_plan_and_execute_jiritsu_ram_install(self) -> None:
        from contextlib import ExitStack
        from unittest import mock

        def _fake_packager(
            build_dir: Path,
            *,
            target: str = "ilce_6100",
            card_out: Path,
            script_out: Path,
            mods: list[Path] | None = None,
            slim: bool = False,
        ) -> dict[str, object]:
            del script_out, slim
            card_out.mkdir(parents=True, exist_ok=True)
            tar_path = card_out / "MLV2.TAR"
            with tarfile.open(tar_path, "w") as tf:
                tf.add(build_dir / "core.bin", arcname="core.bin")
                tf.add(build_dir / "mlv2_guard_arm", arcname="guard")
                tf.add(build_dir / "mlv2.req", arcname="mlv2.req")
                for mod_path in mods or []:
                    tf.add(mod_path, arcname=mod_path.name)
            raw = tar_path.read_bytes()
            return {
                "target": target,
                "tar_path": str(tar_path),
                "tar_bytes": len(raw),
                "tar_sha256": hashlib.sha256(raw).hexdigest(),
            }

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            data_dir = tmp_path / "data"
            bdir = _create_fake_mlv2_dir(tmp_path / "mlv2_ilce_7rm4", target="ilce_7rm4")
            mod_dir = tmp_path / "mods" / "ilce_7rm4"
            mod_dir.mkdir(parents=True)
            (mod_dir / "ModsTabLook.mod").write_bytes(_make_synthetic_smod_v2("ModsTabLook"))

            calls: list[dict[str, object]] = []
            transport = _FakeJiritsuTransport(
                msc_identity={"model_name": "ILCE-7RM4", "firmware_version": "1.20", "model_code": "ILCE-7RM4"},
                jiritsu_calls=calls,
            )
            svc = CameraService(root=tmp_path, data_dir=data_dir, transport=transport)
            mlv2_status = validate_mlv2_build(bdir)

            with ExitStack() as stack:
                # When running standalone or against prism-research main before #1725 lands,
                # patch only the companion Jiritsu registry + packager to unit-test CameraService wiring.
                # When prism-research#1725 is present, exercise the real companion implementations directly.
                if not HAS_COMPANION_PRISM_RESEARCH_1725:
                    patched_targets = dict(camera_service.JIRITSU_RAM_TARGETS)
                    patched_targets["ilce_7rm4"] = object()
                    stack.enter_context(mock.patch.object(camera_service, "JIRITSU_RAM_TARGETS", patched_targets))
                    stack.enter_context(mock.patch.object(camera_service, "build_mlv2_sd_package", _fake_packager))

                cam = svc.detect_camera(mlv2_status=mlv2_status)
                self.assertEqual(cam["state"], "msc_jiritsu_ram")
                self.assertEqual(cam["bootstrap_mode"], "jiritsu_ram_only")
                self.assertEqual(cam["qualification"], "reference")

                cat = build_catalog(root=tmp_path, data_dir=data_dir, bundle_dir=tmp_path, target_id="ilce_7rm4")
                sel = {"runtime_mods": {"mods_tab_look": True}, "pmca_tweaks": {}}

                # Wrong firmware version fails closed in plan_install.
                wrong_fw_cam = {**cam, "firmware_version": "1.10"}
                wrong_fw_plan = svc.plan_install(sel, cat, wrong_fw_cam, mlv2_status)
                self.assertTrue(any("1.10" in str(e) for e in wrong_fw_plan["blocking_errors"]))

                # Wrong catalog target fails closed.
                wrong_cat = build_catalog(root=tmp_path, data_dir=data_dir, bundle_dir=tmp_path, target_id="ilce_6400")
                wrong_plan = svc.plan_install(sel, wrong_cat, cam, mlv2_status)
                self.assertTrue(wrong_plan["blocking_errors"])

                # Missing libJit.so fails closed.
                missing_libjit_plan = svc.plan_install(sel, cat, cam, mlv2_status)
                self.assertTrue(any("libJit.so" in str(e) for e in missing_libjit_plan["blocking_errors"]))

                # PMCA flash tweaks are blocked on jiritsu_ram_only bodies.
                libjit = bdir / "libJit.so"
                libjit.write_bytes(b"\x7fELF" + b"J" * 256)
                tweak_plan = svc.plan_install(
                    {"runtime_mods": {"mods_tab_look": True}, "pmca_tweaks": {"recLimit": True}},
                    cat,
                    cam,
                    mlv2_status,
                )
                self.assertTrue(any("PMCA" in str(e) for e in tweak_plan["blocking_errors"]))

                # Valid plan + execute succeeds and packages slim MLV2.TAR.
                plan_ok = svc.plan_install(sel, cat, cam, mlv2_status)
                self.assertEqual(plan_ok["blocking_errors"], [])
                self.assertEqual(plan_ok["target_id"], "ilce_7rm4")
                self.assertTrue(plan_ok["needs_jiritsu_ram_install"])
                self.assertFalse(plan_ok["needs_debugger_bootstrap"])
                self.assertFalse(plan_ok["needs_runtime_sync"])
                self.assertTrue(any(c["kind"] == "jiritsu_ram_install" for c in plan_ok["confirmation_items"]))

                receipt = svc.execute_install(plan_ok, cat, mlv2_status, confirmed_permanent=True)
                self.assertEqual(receipt["status"], "success")
                self.assertEqual(len(calls), 1)
                self.assertEqual(calls[0]["target_id"], "ilce_7rm4")
                self.assertTrue(calls[0]["poll_receipt"])
                with tarfile.open(calls[0]["archive_path"], "r") as tf:
                    self.assertEqual(
                        sorted(tf.getnames()),
                        sorted(["core.bin", "guard", "mlv2.req", "ModsTabLook.mod"]),
                    )

    def test_detect_camera_debugger_ready_default_model_and_subbuild(self) -> None:
        from contextlib import contextmanager

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bdir = _create_fake_mlv2_dir(tmp_path / "mlv2_ilce_7rm4", target="ilce_7rm4")
            mlv2_status = validate_mlv2_build(bdir)
            entries = mlv2_status["entry_ints"]

            class _FakeDebuggerTransport:
                def detect_msc_identity(self):
                    return {"model_name": "ILCE-7RM4", "firmware_version": "1.20"}

                @contextmanager
                def debugger_session(self):
                    yield object()

            svc = CameraService(root=tmp_path, data_dir=tmp_path / "data", transport=_FakeDebuggerTransport())
            expected_branches = svc._expected_v2_branches(entries, 0)
            hook_keys = list(TARGET_MLV2_LAYOUTS["ilce_7rm4"]["hooks"].keys())
            fake_details = {
                "hooks": {k: (b + b"\x00" * 8).hex() for k, b in zip(hook_keys, expected_branches)},
                "testcmd_bias": 0,
                "core_present": True,
                "remote_core_bytes": None,
                "staged_mods": [],
                "uptime": "10.0",
                "im_pid": 123,
                "im_comm": "im.elf",
                "debugger_info": {},
                "log_tail": "oril_id=6458d180",
                "version_txt": "39110_04.2020071501\n",
                "caution_md5": None,
            }
            svc._inspect_debugger_state = lambda dbg, target_id="ilce_6400": fake_details  # type: ignore[method-assign]
            cam = svc.detect_camera(mlv2_status=mlv2_status)
            self.assertEqual(cam["state"], "debugger_ready")
            self.assertEqual(cam["model_name"], "ILCE-7RM4")
            self.assertEqual(cam["mlv2_hook_state"], "v2")
            self.assertEqual(cam["subbuild_id"], "1.20")
            self.assertEqual(cam["resolved_target_id"], "ilce_7rm4")


class TestIlce7rm4GuiAndUi(unittest.TestCase):
    def test_gui_target_id_and_set_target_profile(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            api = gui.ModManagerApi(root=tmp_path, data_dir=tmp_path / "data")
            self.assertEqual(api._target_id(), "ilce_6400")

            res = api.set_target_profile("ilce_7rm4")
            self.assertEqual(res["target_id"], "ilce_7rm4")
            self.assertEqual(res["catalog"]["target_id"], "ilce_7rm4")
            self.assertEqual(res["catalog"]["target_model"], "ILCE-7RM4")
            self.assertEqual(res["catalog"]["firmware_version"], "1.20")
            self.assertEqual(api._target_id(), "ilce_7rm4")

            # Reloading a fresh ModManagerApi instance preserves ilce_7rm4 without coercing to ilce_6400.
            api_reloaded = gui.ModManagerApi(root=tmp_path, data_dir=tmp_path / "data")
            self.assertEqual(api_reloaded._target_id(), "ilce_7rm4")

            for bad_target in ("ilce_7rm4a", "a7riv"):
                with self.assertRaises(ValueError):
                    api.set_target_profile(bad_target)

    def test_ui_html_and_js_expose_ilce_7rm4_and_jiritsu_state(self) -> None:
        html = (REPO_ROOT / "tools" / "mod_manager_ui" / "index.html").read_text(encoding="utf-8")
        js = (REPO_ROOT / "tools" / "mod_manager_ui" / "app.js").read_text(encoding="utf-8")

        self.assertIn('<option value="ilce_7rm4">ILCE-7RM4 (FW 1.20)</option>', html)
        self.assertNotIn("ilce_7rm4a", html)

        self.assertIn('targetId === "ilce_7rm4"', js)
        self.assertIn("--target ilce_7rm4", js)
        self.assertIn("ILCE-7RM4 (FW 1.20)", js)
        self.assertIn('cam.state === "msc_jiritsu_ram"', js)
        self.assertIn('st === "msc_jiritsu_ram"', js)

    def test_mod_manager_spec_bundles_ilce_7rm4_mods_mlv2_and_sd_boot(self) -> None:
        import ast

        spec_path = REPO_ROOT / "tools" / "mod_manager.spec"
        source = spec_path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(spec_path))

        target_subs: tuple[str, ...] = ()
        dest_sub_map: dict[str, str] = {}
        mlv2_fnames: tuple[str, ...] = ()
        sd_boot_scripts: tuple[str, ...] = ()
        mlv2_env_keys: tuple[str, ...] = ()

        for node in ast.walk(tree):
            if isinstance(node, ast.For) and isinstance(node.target, ast.Name):
                if node.target.id == "_target_sub" and isinstance(node.iter, ast.Tuple):
                    target_subs = ast.literal_eval(node.iter)
                elif node.target.id == "fname" and isinstance(node.iter, ast.Tuple):
                    vals = ast.literal_eval(node.iter)
                    if "core.bin" in vals:
                        mlv2_fnames = vals
                elif node.target.id == "_sh" and isinstance(node.iter, ast.Tuple):
                    sd_boot_scripts = ast.literal_eval(node.iter)
            elif isinstance(node, ast.Assign):
                for tgt in node.targets:
                    if isinstance(tgt, ast.Name) and tgt.id == "_dest_sub":
                        if isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Attribute):
                            if isinstance(node.value.func.value, ast.Dict):
                                dest_sub_map = ast.literal_eval(node.value.func.value)
                    elif isinstance(tgt, ast.Name) and tgt.id == "_mlv2_candidates":
                        if isinstance(node.value, ast.ListComp):
                            gen = node.value.generators[0]
                            if isinstance(gen.iter, ast.Tuple):
                                mlv2_env_keys = ast.literal_eval(gen.iter)

        self.assertIn("ilce_7rm4", target_subs)
        self.assertEqual(dest_sub_map.get("ilce_7rm4"), "bundled_tools/mlv2_ilce_7rm4")
        self.assertIn("libJit.so", mlv2_fnames)
        self.assertIn("sd_boot_ilce7rm4.sh", sd_boot_scripts)
        packager = (REPO_ROOT / "tools/research/package_mlv2_sd.py").read_text(encoding="utf-8")
        needed = set(re.findall(r"tools/native_camera/mlv2/(sd_boot_\w+\.sh)", packager))
        self.assertEqual(needed, set(sd_boot_scripts))
        for name in needed:
            self.assertTrue((REPO_ROOT / "tools/native_camera/mlv2" / name).is_file(), name)
        self.assertIn("BIONZX_MLV2_DIR_ILCE7RM4", mlv2_env_keys)


class TestCrossRepoIlce7rm4Integration(unittest.TestCase):
    def test_alias_table_parity_across_manager_modules(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            for idx, alias in enumerate(EXPECTED_ILCE_7RM4_ALIASES):
                self.assertEqual(_normalize_catalog_target(alias), "ilce_7rm4")
                self.assertEqual(get_debugger_target(alias).target_id, "ilce_7rm4")
                bdir = _create_fake_mlv2_dir(tmp_path / f"alias_{idx}", target=alias)
                self.assertEqual(validate_mlv2_build(bdir)["target_id"], "ilce_7rm4")

            # Confirm a7riv is unmapped / rejected across all three manager tables.
            self.assertNotEqual(_normalize_catalog_target("a7riv"), "ilce_7rm4")
            with self.assertRaises(KeyError):
                get_debugger_target("a7riv")
            bad_dir = _create_fake_mlv2_dir(tmp_path / "alias_a7riv", target="a7riv")
            with self.assertRaises(ValueError):
                validate_mlv2_build(bad_dir)

    @unittest.skipUnless(
        HAS_COMPANION_PRISM_RESEARCH_1725,
        "requires companion AlphaPrism-dev/prism-research#1725 (ilce_7rm4 in JIRITSU_RAM_TARGETS)",
    )
    def test_real_prism_research_jiritsu_and_sd_package_integration(self) -> None:
        from tools.research.jiritsu_ram_install import JIRITSU_RAM_TARGETS, get_jiritsu_target
        from tools.research.package_mlv2_sd import build_mlv2_sd_package

        self.assertIn("ilce_7rm4", JIRITSU_RAM_TARGETS)
        for alias in EXPECTED_ILCE_7RM4_ALIASES:
            self.assertEqual(get_jiritsu_target(alias).target_id, "ilce_7rm4", alias)

        # Cross-repo wrong-target guard: a7riv stays owned by ilce_7rm4a in prism-research.
        self.assertEqual(get_jiritsu_target("a7riv").target_id, "ilce_7rm4a")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bdir = _create_fake_mlv2_dir(tmp_path / "mlv2_ilce_7rm4", target="ilce_7rm4")
            mod_path = tmp_path / "ModsTabLook.mod"
            mod_path.write_bytes(_make_synthetic_smod_v2("ModsTabLook"))

            pkg = build_mlv2_sd_package(
                bdir,
                target="ilce_7rm4",
                card_out=tmp_path / "card",
                script_out=tmp_path / "companion",
                mods=[mod_path],
                slim=True,
            )
            tar_path = Path(str(pkg["tar_path"]))
            self.assertTrue(tar_path.is_file())
            with tarfile.open(tar_path, "r") as tf:
                self.assertEqual(
                    sorted(tf.getnames()),
                    sorted(["core.bin", "guard", "mlv2.req", "ModsTabLook.mod"]),
                )


if __name__ == "__main__":
    unittest.main()
