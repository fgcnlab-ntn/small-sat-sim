"""Plot one SFC from window-statistics CSV without loading orbital data."""

import argparse
import csv
from pathlib import Path

from GSFC.results import plot_selected_sfc


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path, required=True, help="Window-based sfc_delay.csv")
    parser.add_argument("--plot-sfc-id", type=int, default=0, help="SFC to display (default: 0)")
    parser.add_argument("--output", type=Path, help="Figure directory; defaults to CSV directory")
    args = parser.parse_args(argv)
    try:
        with args.csv.open(newline="", encoding="utf-8-sig") as file:
            rows = list(csv.DictReader(file))
        output = args.output if args.output is not None else args.csv.parent
        plot_selected_sfc(output, rows, args.plot_sfc_id)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(f"Saved {output / f'selected_sfc_{args.plot_sfc_id}_delay.png'} and .svg")


if __name__ == "__main__":
    main()
