"""Run the YouTube pass now (ignores the hourly wait) and rebuild the database. From ~/sermon-app:
    .venv/bin/python scripts/youtube_run.py"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import db  # noqa: E402
import youtube  # noqa: E402

print(json.dumps(youtube.run(force=True), indent=1))
print(json.dumps({k: v for k, v in db.build().items() if k != "missing_sundays"}, indent=1))
