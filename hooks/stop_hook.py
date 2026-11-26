"""Launcher so the hook runs from the plugin folder without installing anything."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from evidence_gate.hook import main  # noqa: E402

main()
