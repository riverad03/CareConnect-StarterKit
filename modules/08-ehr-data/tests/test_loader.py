"""Synthetic data loader (requirement 4)."""

from __future__ import annotations

import json

import pytest

from conftest import TABLE, make_bundle, sensitive_tokens
from ehr import loader
from ehr.backends.dynamodb import DynamoDbBackend


def scan_all(client) -> list[dict]:
    return client.scan(TableName=TABLE)["Items"]


def test_loads_counts(aws_env, settings, bundles_dir):  # 4.1, 4.4
    counts = loader.load(DynamoDbBackend(TABLE, aws_env), sorted(bundles_dir.glob("*.json")), settings)
    assert counts == {"patients": 3, "resources": 11, "lookups": 3, "stale_lookups_removed": 0}


def test_idempotent(aws_env, settings, bundles_dir):  # 4.2
    store = DynamoDbBackend(TABLE, aws_env)
    paths = sorted(bundles_dir.glob("*.json"))
    loader.load(store, paths, settings)
    first = sorted(json.dumps(i, sort_keys=True) for i in scan_all(aws_env))
    loader.load(store, paths, settings)
    assert sorted(json.dumps(i, sort_keys=True) for i in scan_all(aws_env)) == first


def test_untagged_bundle_refused_before_any_write(aws_env, settings, bundles_dir):  # 4.3
    bundle = make_bundle("p-003")
    del bundle["entry"][0]["resource"]["meta"]
    (bundles_dir / "zz-untagged.json").write_text(json.dumps(bundle))
    with pytest.raises(loader.UntaggedData, match="zz-untagged.json"):
        loader.load(DynamoDbBackend(TABLE, aws_env), sorted(bundles_dir.glob("*.json")), settings)
    assert scan_all(aws_env) == []


def test_lookup_keys_hold_no_raw_values(aws_env, settings, bundles_dir):
    loader.load(DynamoDbBackend(TABLE, aws_env), sorted(bundles_dir.glob("*.json")), settings)
    keys = " ".join(i["pk"]["S"] + " " + i["sk"]["S"] for i in scan_all(aws_env)).casefold()
    assert not [t for t in sensitive_tokens() if t.casefold() in keys]


def test_cli_prints_counts_only(aws_env, settings, bundles_dir, tmp_path, capsys):  # 4.4, 4.5
    config = tmp_path / "config.json"
    from conftest import CONFIG
    config.write_text(json.dumps(CONFIG))
    code = loader.main(["--bundles", str(bundles_dir), "--table", TABLE, "--config-file", str(config), "--region", "us-east-1"])
    out = capsys.readouterr()
    assert code == 0
    assert "loaded 3 patients, 11 resources, 3 verification lookups" in out.out
    assert not [t for t in sensitive_tokens() if t.casefold() in (out.out + out.err).casefold()]


def test_cli_untagged_exits_1(aws_env, bundles_dir, tmp_path, capsys):
    from conftest import CONFIG
    config = tmp_path / "config.json"
    config.write_text(json.dumps(CONFIG))
    bundle = make_bundle("p-001")
    bundle["entry"][1]["resource"]["meta"]["tag"] = []
    (bundles_dir / "p-001.json").write_text(json.dumps(bundle))
    assert loader.main(["--bundles", str(bundles_dir), "--table", TABLE, "--config-file", str(config)]) == 1
    assert "p-001.json" in capsys.readouterr().err
