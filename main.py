"""Run the satellite versus Taipei LLM latency experiment."""
import argparse
from pathlib import Path

from sim.evaluation import run_experiment


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=Path(__file__).with_name('config.json'))
    parser.add_argument('--no-progress', action='store_true')
    args = parser.parse_args()
    output, summaries = run_experiment(args.config, progress=not args.no_progress)
    print(f'Results: {output}')
    for row in summaries:
        print(f"{row['placement']:9} {row['capacity_tflops']:g} TFLOP/s: "
              f"{row['success']}/{row['requests']} successful; mean={row['mean_ms']} ms")


if __name__ == '__main__':
    main()
