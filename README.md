# prism-manager

Cross-platform AlphaPrism Mod Manager desktop client, Windows installer, and future shared Rust core.

- **Maintainer:** `@alexscemo` (Org owner: `@ivica00`)
- **Extracted from:** [`AlphaPrism-dev/prism-research`](https://github.com/AlphaPrism-dev/prism-research) with full Git history preserved.

## Current Layout (Initial Extraction)
- `src/a6400/mod_manager/` — Mod Manager Python backend (`camera_service`, `catalog`, `sd_sync`, `smod`, `updates`, etc.)
- `tools/mod_manager_gui.py`, `tools/mod_manager_ui/`, `tools/mod_manager.spec` — desktop GUI & packaging spec
- `installer/` — Inno Setup / WebView2 / driver installer scripts
- Coupled helper modules (`usb_debugger_compat.py`, `camera_debugger.py`, `deploy_native_usb_debugger.py`, `setup_usb_debugger.py`, `reload_mod.py`) included so the repo is immediately self-contained and ready for refactoring.
