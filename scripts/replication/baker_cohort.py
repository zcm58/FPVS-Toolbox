"""Replay the published Baker cohort from reviewed EEGLAB epochs."""

import argparse
from pathlib import Path

from Main_App.validation.baker import (
    COHORT as COHORT,
    CONDITIONS as CONDITIONS,
    REGIONS as REGIONS,
    ODD_HZ as ODD_HZ,
    BASE_HZ as BASE_HZ,
    baker_corrected as baker_corrected,
    replay as replay,
)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("ids", nargs="*", help="Default is the complete analyzed cohort.")
    args = parser.parse_args()
    ids = args.ids or COHORT
    if not set(ids) <= set(COHORT) or len(set(ids)) != len(ids):
        parser.error("Use distinct three-digit participant IDs from the published cohort")
    args.output.mkdir(exist_ok=True, parents=True)
    for pid in ids:
        replay(args.input, args.output, pid)
        print(f"{pid} complete", flush=True)
