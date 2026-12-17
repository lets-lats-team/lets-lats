import json
from pathlib import Path

import pytest

from worker.scripts.build_shdx_catalog import build, unique


def test_duplicate_id_and_version():
    with pytest.raises(ValueError, match="중복"):
        unique([{"ID": "A"}, {"ID": "A"}])
    with pytest.raises(ValueError, match="버전"):
        build({"latsVersion": "1.9.14.2"}, {})


def test_check_catalog_matches_exportable_models():
    root = Path(__file__).resolve().parents[2]
    source = json.loads((root / "catalog/lats-1.9.14.0-models.json").read_text(encoding="utf8"))
    checks = json.loads((root / "web/src/lib/shdxCatalog.json").read_text(encoding="utf8"))
    assert checks["version"] == source["latsVersion"]
    assert checks["pipes"]["25"] == [19.05, 28.58, 34.9]
    expected = {m["model"]: m for m in source["models"] if m.get("shdDraft") or m.get("shdVerified")}
    actual = checks["indoor"] | checks["outdoor"]
    assert set(actual) == set(expected)
    assert len({r["id"] for r in actual.values()}) == len(expected)
    for name, row in actual.items():
        model = expected[name]
        assert row["kw"] == model["coolingKw"]
        if name in checks["outdoor"]:
            assert row["id"] == model["shdUnitId"]
            assert row["code"] == model["typeCode"]
            for key in ("normal", "large"):
                assert str(row[key]) in checks["pipes"]
        elif specs := model.get("shdSpecs"):
            assert row["power"] == pytest.approx(specs["ratedPowerKw"])
            assert row["current"] == pytest.approx(specs["fla"])
