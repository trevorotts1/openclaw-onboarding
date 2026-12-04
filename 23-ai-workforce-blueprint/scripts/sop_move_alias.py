#!/usr/bin/env python3
"""sop_move_alias.py — kept for old callers; the one alias resolver is sop_path_alias.py."""
import os, runpy
runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), "sop_path_alias.py"), run_name="__main__")
