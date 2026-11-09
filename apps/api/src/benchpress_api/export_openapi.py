"""Write the OpenAPI schema to a file: `python -m benchpress_api.export_openapi <path>`.

Used by `pnpm --filter api-client generate`. Output is deterministic (stable key
order, LF line endings, trailing newline) so CI can diff it against the commit.
"""

import json
import sys
from pathlib import Path
from typing import Any

from benchpress_api.main import create_app
from benchpress_api.settings import Settings


def render_schema() -> str:
    # The schema does not depend on settings; "dev" just satisfies the required field.
    schema: dict[str, Any] = create_app(Settings(environment="dev")).openapi()
    return json.dumps(schema, indent=2, ensure_ascii=False) + "\n"


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: python -m benchpress_api.export_openapi <output-path>", file=sys.stderr)
        return 2
    Path(argv[0]).write_text(render_schema(), encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
