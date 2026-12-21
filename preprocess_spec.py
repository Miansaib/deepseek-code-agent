"""Convert the two architecture Markdown files into one structured spec.json.

    python preprocess_spec.py --doc inputs/Architecture_Documentation.md \
        --views inputs/Architecture_View.md --out inputs/spec.json
"""
import argparse
from pathlib import Path

from preprocess.build_spec import build_spec, summary, to_json


def main():
    ap = argparse.ArgumentParser(description="Architecture Markdown + PlantUML -> spec.json")
    ap.add_argument("--doc", default="inputs/Architecture_Documentation.md")
    ap.add_argument("--views", default="inputs/Architecture_View.md")
    ap.add_argument("--out", default="inputs/spec.json")
    args = ap.parse_args()

    doc, views = Path(args.doc), Path(args.views)
    spec = build_spec(doc.read_text(encoding="utf-8"), views.read_text(encoding="utf-8"),
                      doc.name, views.name)
    Path(args.out).write_text(to_json(spec), encoding="utf-8")
    print(f"Wrote {args.out} ({Path(args.out).stat().st_size:,} bytes)")
    print(summary(spec))


if __name__ == "__main__":
    main()
