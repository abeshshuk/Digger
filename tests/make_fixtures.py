"""Build tests/fixtures/history.json from a copy of your Digger database: finished downloads (what Digger
picked for each track) and the files you rejected. Run when the history has grown:
    python3 tests/make_fixtures.py "<copy of digger.db>"
The fixture keeps only track facts and remote file names - no account details."""
import json
import os
import re
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import downloads  # noqa: E402

KEYS = ("title", "artist", "base", "mix", "seconds", "dead", "various", "position", "release", "label", "year", "remixers", "vocalists")


def main(db):
    c = sqlite3.connect(db)
    c.row_factory = sqlite3.Row
    out = []
    for j in c.execute("""SELECT id, album_id, video_id, user, file, status, log, step FROM dg_queue
                          WHERE kind='track' AND video_id IS NOT NULL AND video_id NOT LIKE 'pos:%'
                          AND status IN ('done', 'check') AND file IS NOT NULL AND user NOT IN ('Soulseek app', '')
                          AND album_id NOT LIKE 'ia:%' AND file NOT LIKE '%[YT%' ORDER BY id"""):
        try:
            info = downloads.track_info(c, j["album_id"], j["video_id"])
        except Exception:
            continue
        if os.path.splitext(j["file"].replace("\\", "/"))[1].lower().lstrip(".") not in downloads.AUDIO:
            continue                                   # a YouTube copy or a whole folder, not a Soulseek file
        rej = re.findall(r"^rejected ([^:]+): (.+)$", "\n".join(json.loads(j["log"] or "[]")), re.M)
        out.append({"id": j["id"], "info": {k: info.get(k) for k in KEYS},
                    "picked": {"user": j["user"], "path": j["file"]}, "status": j["status"], "step": j["step"] or 1,
                    "rejected": [{"user": u, "path": p} for u, p in rej if (u, p) != (j["user"], j["file"])]})
    os.makedirs(os.path.join(os.path.dirname(__file__), "fixtures"), exist_ok=True)
    with open(os.path.join(os.path.dirname(__file__), "fixtures", "history.json"), "w") as f:
        json.dump(out, f, indent=0, ensure_ascii=False)
    print(len(out), "tracks")


if __name__ == "__main__":
    main(sys.argv[1])
