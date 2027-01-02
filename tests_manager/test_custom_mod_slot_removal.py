"""Hermetic tests for removing user-imported mods that occupy missing built-in slots."""
from __future__ import annotations

import base64
import contextlib
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
TESTS_DIR = Path(__file__).resolve().parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from _external_research_deps import ensure_external_research_deps  # noqa: E402

HAS_REAL_PRISM_RESEARCH = ensure_external_research_deps()

from src.a6400.mod_manager.catalog import (  # noqa: E402
    build_catalog,
    import_custom_mod_bytes,
    remove_custom_mod,
)
from src.a6400.mod_manager.smod import SMOD_MAGIC, SmodError, fnv1a_32  # noqa: E402
from tools.mod_manager_gui import ModManagerApi  # noqa: E402


def _make_smod_v2(name: str = "Test Mod", code: bytes = b"\x70\x47\x00\xbf") -> bytes:
    hdr = struct.pack(
        "<III32s6I",
        SMOD_MAGIC,
        2,
        0,
        name.encode("ascii")[:31],
        len(code),
        fnv1a_32(code),
        0,
        0,
        0,
        0,
    )
    return hdr + code


def _entry(catalog: dict[str, object], mod_id: str) -> dict[str, object]:
    return next(m for m in catalog["runtime_mods"] if m["id"] == mod_id)


class TestBuiltinSlotRemoval(unittest.TestCase):
    def test_import_marks_slot_removable_and_remove_clears_slot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            root = tmp_path / "repo"
            root.mkdir()
            bundle = tmp_path / "bundle"
            bundle.mkdir()
            data_dir = tmp_path / "data"
            slot = data_dir / "builtin_mods" / "ilce_6100" / "ClassicChrome.mod"
            other_target_copy = data_dir / "builtin_mods" / "ilce_6400" / "MenuTouchFull.mod"
            other_target_copy.parent.mkdir(parents=True)
            other_target_copy.write_bytes(_make_smod_v2("MenuTouchFull"))

            cc = _make_smod_v2("Classic Chrome")
            added = import_custom_mod_bytes(
                "ClassicChrome.mod",
                cc,
                data_dir,
                target_id="ilce_6100",
                root=root,
                bundle_dir=bundle,
            )
            self.assertEqual(added["id"], "classic_chrome")
            self.assertIs(added["builtin"], True)
            self.assertIs(added["removable"], True)
            self.assertEqual(Path(added["path"]), slot.resolve())
            self.assertTrue(slot.is_file())

            catalog = build_catalog(
                root=root, data_dir=data_dir, bundle_dir=bundle, target_id="ilce_6100"
            )
            entry = _entry(catalog, "classic_chrome")
            self.assertTrue(entry["available"])
            self.assertIs(entry["builtin"], True)
            self.assertIs(entry["removable"], True)
            self.assertEqual(Path(entry["path"]), slot.resolve())
            for other in catalog["runtime_mods"]:
                if other["id"] != "classic_chrome":
                    self.assertFalse(other.get("removable"), other["id"])

            self.assertTrue(remove_custom_mod("classic_chrome", data_dir, target_id="ilce_6100"))
            self.assertFalse(slot.exists())
            self.assertTrue(other_target_copy.is_file())

            rebuilt = build_catalog(
                root=root, data_dir=data_dir, bundle_dir=bundle, target_id="ilce_6100"
            )
            gone = _entry(rebuilt, "classic_chrome")
            self.assertFalse(gone["available"])
            self.assertIs(gone["builtin"], True)
            self.assertIs(gone["removable"], False)
            self.assertIsNone(gone["path"])
            for other in rebuilt["runtime_mods"]:
                self.assertFalse(other.get("removable"), other["id"])

            with self.assertRaises(ValueError):
                remove_custom_mod("classic_chrome", data_dir, target_id="ilce_6100")

            again = import_custom_mod_bytes(
                "ClassicChrome.mod",
                _make_smod_v2("Classic Chrome v2"),
                data_dir,
                target_id="ilce_6100",
                root=root,
                bundle_dir=bundle,
            )
            self.assertEqual(again["id"], "classic_chrome")
            self.assertIs(again["removable"], True)
            self.assertTrue(slot.is_file())
            self.assertTrue(remove_custom_mod("classic_chrome", data_dir, target_id="ilce_6100"))
            self.assertFalse(slot.exists())

    def test_bundled_artifact_and_repo_builtins_are_not_removable(self) -> None:
        for source in ("bundled", "artifact", "repo"):
            with self.subTest(source=source), tempfile.TemporaryDirectory() as tmp:
                tmp_path = Path(tmp)
                root = tmp_path / "repo"
                root.mkdir()
                bundle = tmp_path / "bundle"
                bundle.mkdir()
                data_dir = tmp_path / "data"
                if source == "bundled":
                    builtin = bundle / "bundled_mods" / "ilce_6100" / "ClassicChrome.mod"
                elif source == "artifact":
                    builtin = root / "artifacts" / "a6100-film-sims" / "ClassicChrome.mod"
                else:
                    builtin = root / "mods" / "ilce_6100" / "ClassicChrome.mod"
                builtin.parent.mkdir(parents=True)
                cc = _make_smod_v2("Classic Chrome")
                builtin.write_bytes(cc)

                catalog = build_catalog(
                    root=root, data_dir=data_dir, bundle_dir=bundle, target_id="ilce_6100"
                )
                entry = _entry(catalog, "classic_chrome")
                self.assertTrue(entry["available"], source)
                self.assertIs(entry["builtin"], True)
                self.assertIs(entry["removable"], False, source)
                self.assertEqual(Path(entry["path"]), builtin.resolve())

                with self.assertRaises(ValueError):
                    remove_custom_mod("classic_chrome", data_dir, target_id="ilce_6100")
                self.assertTrue(builtin.is_file(), source)
                self.assertEqual(builtin.read_bytes(), cc)

                with self.assertRaises(SmodError):
                    import_custom_mod_bytes(
                        "ClassicChrome.mod",
                        _make_smod_v2("Replacement"),
                        data_dir,
                        target_id="ilce_6100",
                        root=root,
                        bundle_dir=bundle,
                    )
                self.assertTrue(builtin.is_file(), source)
                self.assertEqual(builtin.read_bytes(), cc)
                self.assertFalse((data_dir / "builtin_mods" / "ilce_6100" / "ClassicChrome.mod").exists())

    def test_refuses_unknown_and_cross_target_ids_without_deleting(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            root = tmp_path / "repo"
            root.mkdir()
            bundle = tmp_path / "bundle"
            bundle.mkdir()
            data_dir = tmp_path / "data"
            cc = _make_smod_v2("Classic Chrome")
            import_custom_mod_bytes(
                "ClassicChrome.mod",
                cc,
                data_dir,
                target_id="ilce_6100",
                root=root,
                bundle_dir=bundle,
            )
            slot = data_dir / "builtin_mods" / "ilce_6100" / "ClassicChrome.mod"
            self.assertTrue(slot.is_file())

            with self.assertRaises(ValueError):
                remove_custom_mod("not_a_real_mod_id", data_dir, target_id="ilce_6100")
            self.assertTrue(slot.is_file())

            # ClassicChrome is an ILCE-6100 spec; another target's ID check must not touch either path.
            cross_path = data_dir / "builtin_mods" / "ilce_6400" / "ClassicChrome.mod"
            cross_path.parent.mkdir(parents=True)
            cross_path.write_bytes(cc)
            with self.assertRaises(ValueError):
                remove_custom_mod("classic_chrome", data_dir, target_id="ilce_6400")
            self.assertTrue(slot.is_file())
            self.assertTrue(cross_path.is_file())

            with self.assertRaises(ValueError):
                remove_custom_mod("classic_chrome", data_dir, target_id="not_a_target")
            self.assertTrue(slot.is_file())
            self.assertTrue(cross_path.is_file())

    def test_relative_and_symlinked_data_dir_comparisons_and_removal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            root = tmp_path / "repo"
            root.mkdir()
            bundle = tmp_path / "bundle"
            bundle.mkdir()
            cc = _make_smod_v2("Classic Chrome")

            real_data = tmp_path / "real-data"
            real_data.mkdir()
            linked_data = tmp_path / "data-link"
            linked_data.symlink_to(real_data, target_is_directory=True)
            added = import_custom_mod_bytes(
                "ClassicChrome.mod",
                cc,
                linked_data,
                target_id="ilce_6100",
                root=root,
                bundle_dir=bundle,
            )
            self.assertIs(added["removable"], True)
            expected_slot = real_data / "builtin_mods" / "ilce_6100" / "ClassicChrome.mod"
            self.assertEqual(Path(added["path"]), expected_slot.resolve())
            catalog = build_catalog(
                root=root, data_dir=linked_data, bundle_dir=bundle, target_id="ilce_6100"
            )
            self.assertIs(_entry(catalog, "classic_chrome")["removable"], True)
            self.assertTrue(
                remove_custom_mod("classic_chrome", linked_data, target_id="ilce_6100")
            )
            self.assertFalse(expected_slot.exists())

            with contextlib.chdir(tmp_path):
                rel_data = Path("relative-data")
                rel_added = import_custom_mod_bytes(
                    "ClassicChrome.mod",
                    cc,
                    rel_data,
                    target_id="ilce_6100",
                    root=root,
                    bundle_dir=bundle,
                )
                self.assertIs(rel_added["removable"], True)
                rel_catalog = build_catalog(
                    root=root, data_dir=rel_data, bundle_dir=bundle, target_id="ilce_6100"
                )
                self.assertIs(_entry(rel_catalog, "classic_chrome")["removable"], True)
                rel_slot = tmp_path / "relative-data" / "builtin_mods" / "ilce_6100" / "ClassicChrome.mod"
                self.assertTrue(rel_slot.is_file())
                self.assertTrue(
                    remove_custom_mod("classic_chrome", rel_data, target_id="ilce_6100")
                )
                self.assertFalse(rel_slot.exists())

    def test_remove_falls_back_to_appearing_bundled_copy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            root = tmp_path / "repo"
            root.mkdir()
            bundle = tmp_path / "bundle"
            bundle.mkdir()
            data_dir = tmp_path / "data"
            cc = _make_smod_v2("Classic Chrome")
            import_custom_mod_bytes(
                "ClassicChrome.mod",
                cc,
                data_dir,
                target_id="ilce_6100",
                root=root,
                bundle_dir=bundle,
            )
            slot = data_dir / "builtin_mods" / "ilce_6100" / "ClassicChrome.mod"
            bundled = bundle / "bundled_mods" / "ilce_6100" / "ClassicChrome.mod"
            bundled.parent.mkdir(parents=True)
            bundled.write_bytes(_make_smod_v2("Bundled Chrome"))

            before = build_catalog(
                root=root, data_dir=data_dir, bundle_dir=bundle, target_id="ilce_6100"
            )
            before_entry = _entry(before, "classic_chrome")
            self.assertEqual(Path(before_entry["path"]), slot.resolve())
            self.assertIs(before_entry["removable"], True)

            self.assertTrue(remove_custom_mod("classic_chrome", data_dir, target_id="ilce_6100"))
            self.assertFalse(slot.exists())
            self.assertTrue(bundled.is_file())

            after = build_catalog(
                root=root, data_dir=data_dir, bundle_dir=bundle, target_id="ilce_6100"
            )
            after_entry = _entry(after, "classic_chrome")
            self.assertTrue(after_entry["available"])
            self.assertEqual(Path(after_entry["path"]), bundled.resolve())
            self.assertIs(after_entry["removable"], False)
            with self.assertRaises(ValueError):
                remove_custom_mod("classic_chrome", data_dir, target_id="ilce_6100")
            self.assertTrue(bundled.is_file())

    def test_custom_mods_still_import_list_and_remove(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            root = tmp_path / "repo"
            root.mkdir()
            bundle = tmp_path / "bundle"
            bundle.mkdir()
            data_dir = tmp_path / "data"
            custom = _make_smod_v2("Custom Overlay")
            added = import_custom_mod_bytes(
                "CustomOverlay.mod",
                custom,
                data_dir,
                root=root,
                bundle_dir=bundle,
            )
            self.assertEqual(added["id"], "custom:CustomOverlay.mod")
            self.assertIs(added["builtin"], False)
            catalog = build_catalog(
                root=root, data_dir=data_dir, bundle_dir=bundle, target_id="ilce_6400"
            )
            self.assertIn("custom:CustomOverlay.mod", {m["id"] for m in catalog["runtime_mods"]})
            self.assertTrue(remove_custom_mod("custom:CustomOverlay.mod", data_dir))
            self.assertFalse(remove_custom_mod("custom:CustomOverlay.mod", data_dir))
            self.assertFalse(
                (data_dir / "custom_mods" / "CustomOverlay.mod").exists()
            )


class TestBuiltinSlotRemovalApi(unittest.TestCase):
    def test_api_removes_user_copy_in_builtin_slot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            root = tmp_path / "repo"
            root.mkdir()
            bundle = tmp_path / "bundle"
            bundle.mkdir()
            data_dir = tmp_path / "data"
            api = ModManagerApi(root=root, data_dir=data_dir)
            cc = _make_smod_v2("Classic Chrome")
            slot = data_dir / "builtin_mods" / "ilce_6100" / "ClassicChrome.mod"
            with mock.patch("src.a6400.mod_manager.catalog.bundle_root", return_value=bundle):
                initial = api.set_target_profile("ilce_6100")
                initial_entry = _entry(initial["catalog"], "classic_chrome")
                self.assertFalse(initial_entry["available"])
                self.assertIs(initial_entry["removable"], False)

                imported = api.import_custom_mod_bytes(
                    "ClassicChrome.mod", base64.b64encode(cc).decode("ascii")
                )
                self.assertEqual(imported["added"]["id"], "classic_chrome")
                self.assertIs(imported["added"]["builtin"], True)
                self.assertIs(imported["added"]["removable"], True)
                imported_entry = _entry(imported["catalog"], "classic_chrome")
                self.assertTrue(imported_entry["available"])
                self.assertIs(imported_entry["removable"], True)
                self.assertTrue(slot.is_file())

                removed = api.remove_custom_mod("classic_chrome")
                self.assertIs(removed["removed"], True)
                self.assertFalse(slot.exists())
                removed_entry = _entry(removed["catalog"], "classic_chrome")
                self.assertFalse(removed_entry["available"])
                self.assertIs(removed_entry["removable"], False)

                with self.assertRaises(ValueError):
                    api.remove_custom_mod("classic_chrome")


if __name__ == "__main__":
    unittest.main()
