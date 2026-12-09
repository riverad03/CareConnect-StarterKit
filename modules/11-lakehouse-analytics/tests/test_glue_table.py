"""The Glue table's columns match the curated row's contract, so Athena reads every field the mapper writes."""

from __future__ import annotations

import json
import re
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((MODULE / "schemas" / "curated_conversation.schema.json").read_text())
ATHENA_TF = (MODULE / "infra" / "athena.tf").read_text()
TYPES = {"string": "string", "boolean": "boolean", "integer": "bigint", "number": "double"}


def glue_columns() -> dict[str, str]:
    block = ATHENA_TF.split("columns = [", 1)[1].split("\n  ]", 1)[0]
    return dict(re.findall(r'\{ name = "([a-z_]+)", type = "([^"]+)" \}', block))


def test_every_schema_field_is_a_column_with_the_right_type():
    columns = glue_columns()
    assert set(columns) == set(SCHEMA["properties"])
    for name, spec in SCHEMA["properties"].items():
        kinds = spec["type"] if isinstance(spec["type"], list) else [spec["type"]]
        kind = next(k for k in kinds if k != "null")
        if kind == "array":
            fields = ",".join(f"{f}:string" for f in spec["items"]["properties"])
            assert columns[name] == f"array<struct<{fields}>>"
        else:
            assert columns[name] == TYPES[kind], name


def test_partition_projection_and_json_serde():
    assert '"projection.enabled"' in ATHENA_TF and '"projection.dt.type"' in ATHENA_TF
    assert "org.openx.data.jsonserde.JsonSerDe" in ATHENA_TF
    assert "dt=$${dt}/" in ATHENA_TF
