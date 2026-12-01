"""Rebuild data/sermons.db and print the report. Run from ~/sermon-app: python3 scripts/build_db.py"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import db  # noqa: E402

print(json.dumps(db.build(), indent=1))
