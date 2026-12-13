#!/usr/bin/env python3
"""Work through the OpenPortsGames backlog into build/openports.html.
See crawler/openports.py for details. The weekly run handles new entries;
use this (the OpenPortsGames workflow) for the first pass over the catalogue.
Resumable: run again until nothing is left.

  python openports.py --max-minutes 60
  python openports.py --render-only
  python openports.py --src ../openportsgames --no-classify   # local checkout, no API calls

Env vars: GH_TOKEN, ANTHROPIC_API_KEY (not needed with --no-classify / --render-only)
"""

import argparse
import os
import sys
import time

from crawler import openports as op
from crawler.classify import AuthError
from crawler.github import GitHub

ROOT = os.path.dirname(os.path.abspath(__file__))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-minutes", type=float, default=0, help="stop and save after this long (0 = no limit)")
    ap.add_argument("--max-classify", type=int, default=None, help="cap Claude calls this run")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--src", help="read the catalogue from a local checkout of Kymie131/openportsgames")
    ap.add_argument("--no-classify", action="store_true")
    ap.add_argument("--render-only", action="store_true")
    args = ap.parse_args()

    out = os.path.join(ROOT, "build", "openports.html")
    d = op.load()
    if not args.render_only:
        if not args.no_classify:
            if not (os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")):
                sys.exit("GH_TOKEN is not set")
            if not os.environ.get("ANTHROPIC_API_KEY"):
                sys.exit("ANTHROPIC_API_KEY is not set")
        deadline = time.time() + args.max_minutes * 60 if args.max_minutes else float("inf")
        gh = GitHub()
        gh.max_wait = 3700  # sit out the hourly REST limit instead of failing
        try:
            op.update(gh, d, 0 if args.no_classify else args.max_classify,
                      deadline=deadline, workers=args.workers, src=args.src)
        except AuthError as ex:
            sys.exit(f"::error::{ex}\nCheck the ANTHROPIC_API_KEY secret (and that API credits are linked).")
        except RuntimeError as ex:
            sys.exit(f"::error::{ex}")
    n, new, left = op.render(d, out)
    print(f"Done: {out}: {n} candidates, {left} left to classify")
    if left:
        print("Run again to continue.")


if __name__ == "__main__":
    main()
