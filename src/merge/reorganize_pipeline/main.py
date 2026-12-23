"""
Command-line entry point.

Usage:
    python3 -m reorganize_pipeline.main input.json output.json
"""

import json
import argparse

from .pipeline import run_pipeline


def main() -> None:
    parser = argparse.ArgumentParser(description="Reorganize extraction results.")
    parser.add_argument("input_file")
    parser.add_argument("output_file")
    args = parser.parse_args()

    with open(args.input_file, "r", encoding="utf-8") as f:
        data = json.load(f)

    organized = run_pipeline(data)

    with open(args.output_file, "w", encoding="utf-8") as f:
        json.dump(dict(organized), f, indent=4, ensure_ascii=False)

    print(f"Saved reorganized JSON to {args.output_file}")


if __name__ == "__main__":
    main()
