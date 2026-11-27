"""Run both demonstrations end to end with the configured (real) LLM and export the
complete artifacts into demos/<demo>/artifacts/ for committing.

    python scripts/run_demos.py               # both demos, unattended
    python scripts/run_demos.py --demo hr_assistant

Uses whatever LLM_PROVIDER / LLM_MODEL / EMBEDDING_PROVIDER are configured in .env.
Runs are stored in the public demo workspace so the deployed UI can show them.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.cli import main as cli_main  # noqa: E402

DEMOS = ["hr_assistant", "procurement_assistant"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--demo", choices=DEMOS + ["all"], default="all")
    ap.add_argument("--interactive", action="store_true")
    args = ap.parse_args()
    demos = DEMOS if args.demo == "all" else [args.demo]
    rc = 0
    for demo in demos:
        base = ROOT / "demos" / demo
        print(f"\n=================== {demo} ===================")
        argv = ["factory", "--brief-file", str(base / "brief.txt"), "--docs", str(base / "documents"), "--public", "--out", str(base / "artifacts")]
        if args.interactive:
            argv.append("--interactive")
        rc |= cli_main(argv)
    return rc


if __name__ == "__main__":
    sys.exit(main())
