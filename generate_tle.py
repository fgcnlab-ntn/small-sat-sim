"""Stage 1: generate a TLE file from config.ini."""
import argparse
from pathlib import Path
from sim.utils import generate_tle
from precompute_topology import ROOT, TLE_PATH, start


def main():
    parser = argparse.ArgumentParser(description="依 config.ini 產生獨立 TLE 檔")
    parser.add_argument("--config", type=Path, default=ROOT / "config.ini")
    parser.add_argument("--output", type=Path, default=TLE_PATH)
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    generate_tle(args.config, epoch=start, output_file=args.output)
    print(args.output)


if __name__ == "__main__":
    main()
