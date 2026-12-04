"""Run a published study with the same implementation as the desktop."""
import argparse
import logging
from pathlib import Path

from .published_replay import run_published_replay
from .studies import STUDIES


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("study", choices=STUDIES)
    parser.add_argument("input", type=Path, help="Extracted public study files")
    parser.add_argument("project", type=Path, help="Existing Toolbox project that will receive the results")
    parser.add_argument("--participant", help="Participant ID; use 'all' for all Rifon recordings (default 301). Other studies run the available cohort if omitted.")
    parser.add_argument("--condition", choices=("50", "51", "both"), default="50", help="Rifon condition")
    parser.add_argument("--recipe", choices=("released_code", "paper_order_100hz"), default="released_code",
                        help="Mazancieux preprocessing specification")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        result = run_published_replay(
            args.study, args.input, args.project, participant=args.participant,
            condition=args.condition, recipe=args.recipe,
            progress=lambda done, total, msg: logging.info("%d/%d  %s", done, total, msg),
        )
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    logging.info("Results saved in %s", result)


if __name__ == "__main__":
    main()
