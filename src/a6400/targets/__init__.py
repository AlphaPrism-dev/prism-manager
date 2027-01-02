"""Namespace-extending package init for prism-manager target modules.

Using pkgutil.extend_path ensures prism-manager's src.a6400.targets modules
(such as usb_debugger_compat) take precedence over pre-split copies when
prism-manager and prism-research are both on PYTHONPATH, while keeping
prism-research target submodules importable.
"""
from __future__ import annotations

from pkgutil import extend_path

__path__ = extend_path(__path__, __name__)
