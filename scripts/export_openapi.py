"""Print the API's OpenAPI document (no database connection needed). Used to generate the UI's types."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mdms.api.app import create_app  # noqa: E402
from mdms.api.config import Settings  # noqa: E402

app = create_app(Settings(database_url="postgresql://unused@localhost/unused"))
print(json.dumps(app.openapi(), indent=2, sort_keys=True))
