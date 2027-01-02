"""Namespace-extending package init for prism-manager target modules.

Extends ``__path__`` via ``pkgutil.extend_path`` so ``prism-manager``'s
``src.a6400.targets.usb_debugger_compat`` takes precedence over pre-split
copies when ``prism-manager`` precedes ``prism-research`` on ``PYTHONPATH``,
while forwarding top-level package exports (``get_profile``, ``list_profiles``,
``ILCE_6400``, ``STATUS_*``, etc.) from any sibling ``src/a6400/targets/__init__.py``.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path
from pkgutil import extend_path

__path__ = extend_path(__path__, __name__)

_THIS_INIT = Path(__file__).resolve()
for _entry in __path__:
    _sibling_init = Path(_entry).resolve() / "__init__.py"
    if _sibling_init == _THIS_INIT or not _sibling_init.is_file():
        continue
    _spec = importlib.util.spec_from_file_location("_prism_research_targets_init", _sibling_init)
    if _spec is not None and _spec.loader is not None:
        _sibling_mod = importlib.util.module_from_spec(_spec)
        _spec.loader.exec_module(_sibling_mod)
        _exported = getattr(_sibling_mod, "__all__", None)
        if _exported is not None:
            for _name in _exported:
                globals()[_name] = getattr(_sibling_mod, _name)
            __all__ = list(_exported)
        else:
            for _name, _val in vars(_sibling_mod).items():
                if not _name.startswith("_"):
                    globals()[_name] = _val
        break
