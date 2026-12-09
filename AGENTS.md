# prism-manager Agent Instructions

Standards pin: `AlphaPrism-dev/.github/standards v1`

## Purpose
Desktop Mod Manager, installer, and shared core for installing, verifying, and syncing mods safely.

## Hard Rules
- English-only repository content.
- Default tests must be hermetic (never access live USB cameras or flash devices).
- Never bypass identity hash checks, SHA-256 verification, or yank-list enforcement.
- Never commit firmware bytes or decompiled output.
