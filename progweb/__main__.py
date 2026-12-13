"""python3 -m progweb run|rank|export  (see README.md)"""
import argparse
import json
import os

from .db import Http, connect
from . import web

HERE = os.path.dirname(os.path.abspath(__file__))


def main():
    ap = argparse.ArgumentParser(prog="progweb")
    ap.add_argument("cmd", choices=["run", "rank", "export"])
    ap.add_argument("--config", default=os.path.join(HERE, "config.json"))
    ap.add_argument("--db", default="progweb.db")
    ap.add_argument("--out", default=".")
    ap.add_argument("--rounds", type=int)
    ap.add_argument("--offline", action="store_true", help="use cached responses only")
    a = ap.parse_args()
    cfg = json.load(open(a.config))
    if a.rounds is not None:
        cfg["rounds"] = a.rounds
    con = connect(a.db)
    if a.cmd == "run":
        web.snowball(Http(con, delay=cfg.get("delay_seconds", 1.0), offline=a.offline), con, cfg)
    if a.cmd in ("run", "rank"):
        stats, djs, prods = web.write_reports(con, a.out, cfg)
        print("\n", stats)
        print("\nTop DJs in the web:")
        for i, r in enumerate(djs[:30], 1):
            tag = f"  [round {r['generation']}]" if r["role"] == "expanded" else ""
            print(f"{i:3}. {r['name']:<28} score {r['score']:<8} shared {r['shared_tracks']:>3}/{r['total_tracks']:<4} "
                  f"seeds: {', '.join(r['seeds_overlapped'][:4])}{tag}")
        print("\nProducers the web plays most:")
        for r in [p for p in prods if not p["already_in_web"]][:25]:
            print(f"     {r['name']:<28} {r['seeds_playing']} seeds, {r['djs_playing']} DJs, {r['plays']} plays")
    if a.cmd == "export":
        n = web.export_tracks(con, os.path.join(a.out, "web_tracks.csv"), cfg.get("decay", 0.5))
        print(f"wrote {n} tracks to web_tracks.csv")


if __name__ == "__main__":
    main()
