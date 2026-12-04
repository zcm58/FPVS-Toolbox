"""Compare Rifon Experiment 2 participant 301 against the released FFT."""

import argparse
import json
from pathlib import Path

from Main_App.validation.rifon import (
    archive_precision as archive_precision,
    error_metrics as error_metrics,
    read_array as read_array,
    verify_dft as verify_dft,
    write_tables as write_tables,
    replay,
)
from rifon_301_inputs import ensure_inputs


def main(base, use_gui_defaults=False, *, held_out_51=False):
    condition = "51" if held_out_51 else "50"
    if held_out_51 and use_gui_defaults:
        raise ValueError("Held-out validation uses the frozen condition-50 reconstruction.")
    source = base / "input"
    hashes = ensure_inputs(source, condition)
    files = {name: source / name for name in hashes}
    out = base / ("gui_default_control" if use_gui_defaults else "output_51" if held_out_51 else "output")
    out.mkdir(parents=True, exist_ok=True)
    metrics = replay(files, out, hashes, condition=condition, use_gui_defaults=use_gui_defaults)
    print(json.dumps({k: metrics[k] for k in ("all", "maximum", "direct_dft")}, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path, help="Working directory for immutable inputs and reports")
    variant = parser.add_mutually_exclusive_group()
    variant.add_argument("--gui-defaults", action="store_true", help="Use historical LW5 GUI transition widths as a control")
    variant.add_argument("--held-out-51", action="store_true", help="Validate the frozen condition-50 settings on condition 51")
    args = parser.parse_args()
    main(args.base, args.gui_defaults, held_out_51=args.held_out_51)
