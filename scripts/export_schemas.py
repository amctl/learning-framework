from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from lf.schema import CourseSpec, LevelSpec  # noqa: E402


def main() -> None:
    out_dir = Path(__file__).resolve().parents[1] / "schemas" / "v0.2"
    out_dir.mkdir(parents=True, exist_ok=True)

    schemas = {
        "course.schema.json": CourseSpec.model_json_schema(),
        "level.schema.json": LevelSpec.model_json_schema(),
    }

    for filename, schema in schemas.items():
        target = out_dir / filename
        target.write_text(json.dumps(schema, indent=2) + "\n", encoding="utf-8")
        print(f"Wrote {target}")


if __name__ == "__main__":
    main()
