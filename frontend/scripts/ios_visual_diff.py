#!/usr/bin/env python3
"""Compare deterministic iOS screenshots without hiding geometry changes.

Usage:
  python3 scripts/ios_visual_diff.py baseline.png actual.png \
    --output-dir artifacts/ios-ui/baseline/diff/onboarding

The diff is an informational pixel metric, not an automatic visual-pass gate.
Different dimensions fail as incomparable; anti-aliasing and prototype/web
rendering differences require a recorded human exemption.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from PIL import Image, ImageChops, ImageDraw


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("baseline", type=Path)
    parser.add_argument("actual", type=Path)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--threshold", type=float, default=0.0,
                        help="Maximum allowed changed-pixel percentage (default: 0; exit 1 above threshold).")
    args = parser.parse_args()

    with Image.open(args.baseline) as raw_a, Image.open(args.actual) as raw_b:
        a = raw_a.convert("RGB")
        b = raw_b.convert("RGB")
        if a.size != b.size:
            report = {
                "status": "incomparable_dimensions",
                "baseline": {"path": str(args.baseline), "size": list(a.size)},
                "actual": {"path": str(args.actual), "size": list(b.size)},
                "action": "Do not upscale to hide layout changes; align device/crop definitions first.",
            }
            args.output_dir.mkdir(parents=True, exist_ok=True)
            (args.output_dir / "report.json").write_text(
                json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            print(json.dumps(report, ensure_ascii=False))
            return 2

        diff = ImageChops.difference(a, b)
        gray = diff.convert("L")
        histogram = gray.histogram()
        total = a.width * a.height
        changed = sum(histogram[1:])
        significant = sum(histogram[16:])
        bounding_box = diff.getbbox()

        amplified = diff.point(lambda value: min(255, value * 4))
        heat = Image.new("RGB", a.size, (8, 10, 16))
        heat.paste(amplified)
        draw = ImageDraw.Draw(heat)
        if bounding_box:
            draw.rectangle(bounding_box, outline=(255, 196, 87), width=2)

        args.output_dir.mkdir(parents=True, exist_ok=True)
        diff_path = args.output_dir / "diff.png"
        heat_path = args.output_dir / "heatmap.png"
        heat.save(heat_path)
        amplified.save(diff_path)

        report = {
            "status": "compared",
            "baseline": {"path": str(args.baseline), "size": list(a.size)},
            "actual": {"path": str(args.actual), "size": list(b.size)},
            "changedPixels": changed,
            "changedPercent": round(changed * 100 / total, 4),
            "significantPixelsChannelDeltaGte16": significant,
            "significantPercent": round(significant * 100 / total, 4),
            "boundingBox": list(bounding_box) if bounding_box else None,
            "diff": str(diff_path),
            "heatmap": str(heat_path),
            "thresholdChangedPercent": args.threshold,
            "thresholdPassed": changed * 100 / total <= args.threshold,
            "note": "Pixel equality does not prove design compliance. Review geometry, text, assets and exemptions.",
        }
        (args.output_dir / "report.json").write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False))
        return 0 if report["thresholdPassed"] else 1


if __name__ == "__main__":
    sys.exit(main())
