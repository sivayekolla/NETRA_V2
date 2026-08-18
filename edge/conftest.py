"""Present so pytest puts `edge/` on sys.path and `netra_edge` imports.

Without this, pytest's prepend import mode inserts `edge/tests/` — the first
directory up the tree without an `__init__.py` — and every test fails at the
import line instead of at anything meaningful.
"""
