"""PR 15 출력 워커 단위 시험: 카탈로그 엄격 로더, 모델 재검사, 역읽기 값 대조(T13), 업로드 클라이언트 설정."""
import copy
import json
from pathlib import Path

import pytest

from worker import jobs
from worker.export import catalog as export_catalog
from worker.export import shd_archive, shd_tree, skeleton


def _write_catalog(path: Path, payload) -> Path:
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def _sample_catalog(lats_version: str = "1.9.14.0") -> dict:
    return {
        "latsVersion": lats_version,
        "models": [
            {"model": "RPUW082X9V", "kind": "OUTDOOR_UNIT", "name": "실외기", "series": "MULTI V i (프리미엄)",
             "combination": "RPUW082X9V", "typeCode": 147, "shdUnitId": "MODU_1391", "shdVerified": True},
            {"model": "RNW072PA2S", "kind": "INDOOR_UNIT", "name": "실내기", "shdVerified": True},
            {"model": "RNW100PA2S", "kind": "INDOOR_UNIT", "name": "실내기", "shdVerified": True},
        ],
    }


def _single_indoor_snapshot(odu: str = "RPUW082X9V", idu: str = "RNW072PA2S", **indoor_extra) -> dict:
    indoor = {"type": "INDOOR", "model": idu, "pipe": {"real_m": 5.0, "elbows": 1}, "height_diff_m": -3.0, **indoor_extra}
    return {"system_name": "ODU-1", "outdoor": {"model": odu}, "root": indoor}


# ---------- 카탈로그 엄격 로더 ----------

def test_load_real_catalog_includes_all_955_models_including_eev_and_boiler():
    cat = export_catalog.load_export_catalog()
    assert cat.lats_version == shd_tree.PROGRAM_VERSION == "1.9.14.0"
    assert len(cat.keys) == 955
    assert len(cat.outdoors) == 724
    assert len(cat.indoors) == 231
    assert cat.has("RPUW082X9V", "OUTDOOR_UNIT")
    assert cat.has("RNW072PA2S", "INDOOR_UNIT")
    # API Catalog.java와 같게 A17 목록의 EEV KIT와 시스템 보일러도 허용한다
    raw = json.loads(export_catalog.CATALOG_PATH.read_text(encoding="utf-8"))
    eev = next(m for m in raw["models"] if m.get("typeName") == "EEV KIT")
    boiler = next(m for m in raw["models"] if m.get("typeName") == "시스템 보일러")
    assert cat.has(eev["model"], "INDOOR_UNIT")
    assert cat.has(boiler["model"], "INDOOR_UNIT")


@pytest.mark.parametrize("bad_payload", [
    [],
    {},
    {"latsVersion": "", "series": "S", "models": [{"model": "A", "kind": "OUTDOOR_UNIT"}]},
    {"latsVersion": "1.9.13.0", "series": "S", "models": [{"model": "A", "kind": "OUTDOOR_UNIT"}]},
    {"latsVersion": "1.9.14.0", "series": "S", "models": []},
    {"latsVersion": "1.9.14.0", "models": [{"model": "A", "kind": "OUTDOOR_UNIT"}]},
    {"latsVersion": "1.9.14.0", "series": " ", "models": [{"model": "A", "kind": "OUTDOOR_UNIT"}]},
    {"latsVersion": "1.9.14.0", "series": "S", "models": [{"model": "A", "kind": "OUTDOOR_UNIT", "series": ""}]},
    {"latsVersion": "1.9.14.0", "series": "S", "models": [{"model": "", "kind": "OUTDOOR_UNIT"}]},
    {"latsVersion": "1.9.14.0", "series": "S", "models": [{"model": " RPUW082X9V ", "kind": "OUTDOOR_UNIT"}]},
    {"latsVersion": "1.9.14.0", "series": "S", "models": [{"model": "RPUW082X9V ", "kind": "OUTDOOR_UNIT"}]},
    {"latsVersion": "1.9.14.0", "series": "S", "models": [
        {"model": "RPUW082X9V", "kind": "OUTDOOR_UNIT", "series": "S1"},
        {"model": "RPUW082X9V", "kind": "OUTDOOR_UNIT", "series": "S2"},
    ]},
    {"latsVersion": "1.9.14.0", "series": "S", "models": [
        {"model": "RPUW082X9V", "kind": "OUTDOOR_UNIT"},
        {"model": "RPUW082X9V", "kind": "OUTDOOR_UNIT"},
    ]},
    {"latsVersion": "1.9.14.0", "series": "S", "models": [{"model": "A", "kind": "BRANCH"}]},
    {"latsVersion": "1.9.14.0", "series": "S", "models": ["not-a-dict"]},
], ids=["not_dict", "empty_dict", "empty_ver", "wrong_ver", "empty_models", "missing_series",
        "blank_series", "entry_empty_series", "empty_model", "padded_model", "trailing_space_model",
        "dup_conflict_series", "dup_same_series", "bad_kind", "bad_entry"])
def test_strict_catalog_loader_rejects_broken_file_without_job_error(tmp_path, bad_payload):
    path = _write_catalog(tmp_path / "models.json", bad_payload)
    with pytest.raises(Exception) as exc:
        export_catalog.load_export_catalog(path)
    assert not isinstance(exc.value, jobs.JobError)


@pytest.mark.parametrize("field,value", [
    ("series", None), ("series", " "), ("combination", None), ("combination", "A,,B"), ("typeCode", None),
    ("typeCode", "147"), ("typeCode", True), ("typeCode", 2**31), ("typeCode", -2**31 - 1), ("shdUnitId", None), ("shdUnitId", "XODU_1031"), ("shdUnitId", "DODU_"), ("shdVerified", None), ("shdVerified", "true"),
])
def test_strict_catalog_loader_requires_outdoor_shd_fields(tmp_path, field, value):
    payload = _sample_catalog()
    payload["models"][0].pop(field) if value is None else payload["models"][0].update({field: value})
    with pytest.raises(RuntimeError):
        export_catalog.load_export_catalog(_write_catalog(tmp_path / "models.json", payload))


@pytest.mark.parametrize("value", [None, "true", 1])
def test_strict_catalog_loader_requires_indoor_shd_verified_bool(tmp_path, value):
    payload = _sample_catalog()
    payload["models"][1].pop("shdVerified") if value is None else payload["models"][1].update({"shdVerified": value})
    with pytest.raises(RuntimeError, match="shdVerified"):
        export_catalog.load_export_catalog(_write_catalog(tmp_path / "models.json", payload))


def test_strict_catalog_loader_accepts_dodu_unit_id_unless_verified(tmp_path):
    payload = _sample_catalog()
    payload["models"][0].update({"shdUnitId": "DODU_1031", "shdVerified": False})
    assert export_catalog.load_export_catalog(_write_catalog(tmp_path / "models.json", payload)).outdoors["RPUW082X9V"].unit_id == "DODU_1031"
    # 확인한 종류의 실외기는 DODU_ ID를 쓸 수 없다(SHD ID 규칙을 확인하기 전이다)
    payload["models"][0]["shdVerified"] = True
    with pytest.raises(RuntimeError, match="DODU_"):
        export_catalog.load_export_catalog(_write_catalog(tmp_path / "verified.json", payload))


def test_real_catalog_verified_outdoors_use_modu_ids_and_every_entry_has_shd_verified():
    raw = json.loads(export_catalog.CATALOG_PATH.read_text(encoding="utf-8"))
    assert all(isinstance(m["shdVerified"], bool) for m in raw["models"])
    assert all(m["shdUnitId"].startswith("MODU_") for m in raw["models"] if m["kind"] == "OUTDOOR_UNIT" and m["shdVerified"])


def test_strict_catalog_loader_does_not_cache_failures_and_recovers(tmp_path):
    path = tmp_path / "models.json"
    with pytest.raises(OSError):
        export_catalog.load_export_catalog(path)
    path.write_text("{깨진 JSON", encoding="utf-8")
    with pytest.raises(json.JSONDecodeError):
        export_catalog.load_export_catalog(path)
    _write_catalog(path, _sample_catalog())
    cat = export_catalog.load_export_catalog(path)
    assert cat.has("RPUW082X9V", "OUTDOOR_UNIT")


def test_worker_main_stops_on_broken_catalog_before_touching_queue(tmp_path, monkeypatch):
    from worker import __main__ as entry

    monkeypatch.setattr(export_catalog, "CATALOG_PATH", _write_catalog(tmp_path / "models.json", {"latsVersion": "1.9.14.0"}))

    def untouched(*a, **k):
        raise AssertionError("큐를 건드리면 안 됨")

    monkeypatch.setattr(entry, "Storage", untouched)
    monkeypatch.setattr(entry, "Db", untouched)
    monkeypatch.setattr(entry, "run_once", untouched)
    with pytest.raises(RuntimeError, match="models"):
        entry.main()


# ---------- 모델 재검사 ----------

def _balanced_snapshot() -> dict:
    return {
        "project_name": "Balanced",
        "system_name": "ODU-BAL",
        "outdoor": {"model": "RPUW082X9V"},
        "root": {
            "type": "BRANCH",
            "pipe": {"real_m": 6.0, "elbows": 2},
            "children": [
                {
                    "type": "BRANCH",
                    "pipe": {"real_m": 4.0, "elbows": 1},
                    "children": [
                        {"type": "INDOOR", "model": "RNW072PA2S", "pipe": {"real_m": 2.5, "elbows": 0}, "height_diff_m": -3.0},
                        {"type": "INDOOR", "model": "RNW100PA2S", "pipe": {"real_m": 3.0, "elbows": 1}, "height_diff_m": -3.0},
                    ],
                },
                {
                    "type": "BRANCH",
                    "pipe": {"real_m": 4.5, "elbows": 1},
                    "children": [
                        {"type": "INDOOR", "model": "RNW072PA2S", "pipe": {"real_m": 2.0, "elbows": 0}, "height_diff_m": -3.0},
                        {"type": "INDOOR", "model": "RNW100PA2S", "pipe": {"real_m": 3.5, "elbows": 1}, "height_diff_m": -3.0},
                    ],
                },
            ],
        },
    }


def test_single_indoor_power_for_supported_models():
    cat = export_catalog.load_export_catalog()
    missing = {"PRLK048A0", "PRLK096A0", "PRLK396A0", "PRLK594A0", "RNW250PY2S", "RNW320PW2S", "RNW520PW2S"}
    supported = {model for model, verified in cat.indoors.items() if verified}
    assert len(supported - missing) == 54
    assert {m for m in supported if (m, "INDOOR_UNIT") not in cat.ratings} == missing
    for model in sorted(supported):
        data = jobs.render_export(_single_indoor_snapshot(idu=model))
        system = shd_archive.read_shd(data)["000_ODU-1"]
        specs = cat.ratings.get((model, "INDOOR_UNIT"))
        expected = specs["m_fRatedPower"] if specs else shd_tree.TEMPLATE["System"]["m_fTotalIndoorPower"]
        assert system["m_fTotalIndoorPower"] == pytest.approx(expected), model


def test_indoor_power_counts_each_unit_and_never_uses_partial_sum():
    snap = _balanced_snapshot()
    system = shd_archive.read_shd(jobs.render_export(snap))["000_ODU-BAL"]
    assert system["m_fTotalIndoorPower"] == pytest.approx(2 * (0.047 + 0.069))
    assert system["m_fTotalFLA"] == shd_tree.TEMPLATE["System"]["m_fTotalFLA"]
    snap["root"]["children"][1]["children"][1]["model"] = "RNW250PY2S"
    mixed = shd_archive.read_shd(jobs.render_export(snap))["000_ODU-BAL"]
    assert mixed["m_fTotalIndoorPower"] == pytest.approx(shd_tree.TEMPLATE["System"]["m_fTotalIndoorPower"])


@pytest.mark.parametrize("power", [-1, float("nan"), float("inf"), shd_tree.F32_MAX / 3])
def test_invalid_indoor_power_or_sum(power):
    ratings = {(model, "INDOOR_UNIT"): {"m_fRatedPower": power} for model in ("RNW072PA2S", "RNW100PA2S")}
    with pytest.raises(shd_tree.SnapshotError):
        shd_tree.build_tree(_balanced_snapshot(), ratings=ratings)


def test_export_uses_independent_model_ratings_for_each_unit():
    snap = _balanced_snapshot()
    snap["outdoor"]["model"] = "RPUW202X9V"
    left, right = snap["root"]["children"]
    left["children"][0]["model"] = "RNW072QT2S"
    right["children"][0]["model"] = "RNW052QB2S"
    original = copy.deepcopy(shd_tree.TEMPLATE)
    tree = shd_archive.read_shd(jobs.render_export(snap))
    outdoor = tree["000_ODU-BAL"]["UnitObject"]
    assert outdoor["m_fNominalCapa"] == 57
    assert outdoor["m_fNominalCapaForBTU"] == pytest.approx(194.49198)
    assert outdoor["m_strPower"] == "3/4/380/60"
    first = next(iter(outdoor["Child"].values()))
    units = [leaf for branch in first["Child"].values() for leaf in branch["Child"].values()]
    fields = ("m_fNominalCapa", "m_fRatedPower", "m_fFLA", "m_fAIRFLOW_RATED", "m_iHzType")
    for unit, expected in zip(units, [(7.2, 0.124, 0.56, 18, 1), (10, 0.069, 1.83, 28, 1),
                                      (5.2, 0.09, 1.6, 17, 1), (10, 0.069, 1.83, 28, 1)], strict=True):
        assert [unit[k] for k in fields] == pytest.approx(expected)
        assert unit["m_strPower"] == "1/2/220/60"
    for field in ("m_fESP", "m_fESPSettingValue"):
        assert units[2][field] == units[3][field] == original["INDOOR"][field]
    assert shd_tree.TEMPLATE == original


@pytest.mark.parametrize("field,value", [("ratedPowerKw", -1), ("fla", True), ("airflow", float("nan")),
                                         ("hzType", 60), ("powerSupply", "bad"), ("m_dUnitType", 0),
                                         ("airflow", 1e-50), ("powerSupply", "-")])
def test_catalog_rejects_invalid_shd_specs(tmp_path, field, value):
    payload = json.loads(export_catalog.CATALOG_PATH.read_bytes())
    row = next(m for m in payload["models"] if m["model"] == "RNW072QT2S")
    row["shdSpecs"][field] = value
    if field == "powerSupply":
        row.pop("powerSupply", None)
    with pytest.raises(RuntimeError, match="shdSpecs"):
        export_catalog.load_export_catalog(_write_catalog(tmp_path / "bad.json", payload))


def test_incomplete_ratings_keep_legacy_export_without_partial_updates(tmp_path):
    cat = export_catalog.load_export_catalog()
    assert cat.indoors["RNW250PY2S"] and cat.indoors["PRLK048A0"]
    assert ("RNW250PY2S", "INDOOR_UNIT") not in cat.ratings
    assert ("PRLK048A0", "INDOOR_UNIT") not in cat.ratings
    snap = _single_indoor_snapshot("GPUW161C2S+RPUW082X9V", "RNW250PY2S")
    legacy = cat.build_kwargs(snap["outdoor"]["model"])
    legacy.pop("ratings")
    assert jobs.render_export(snap) == shd_archive.write_shd(shd_tree.build_tree(snap, **legacy))
    payload = json.loads(export_catalog.CATALOG_PATH.read_bytes())
    row = next(m for m in payload["models"] if m["model"] == "RNW072QT2S")
    del row["shdSpecs"]["airflow"]
    with pytest.raises(RuntimeError, match="shdSpecs"):
        export_catalog.load_export_catalog(_write_catalog(tmp_path / "bad.json", payload))


def test_catalog_rejects_conflicting_outdoor_power(tmp_path):
    payload = json.loads(export_catalog.CATALOG_PATH.read_bytes())
    row = next(m for m in payload["models"] if m["model"] == "RPUW202X9V")
    row["powerSupply"] = "1/2/220/60"
    with pytest.raises(RuntimeError, match="shdSpecs"):
        export_catalog.load_export_catalog(_write_catalog(tmp_path / "bad.json", payload))


def test_model_validation_accepts_cascade_balanced_and_single_indoor_without_children():
    cat = export_catalog.load_export_catalog()
    balanced = _balanced_snapshot()
    export_catalog.validate_snapshot_models(skeleton.SNAPSHOT, cat)
    export_catalog.validate_snapshot_models(balanced, cat)
    export_catalog.validate_snapshot_models(_single_indoor_snapshot(), cat)
    bal_data = jobs.render_export(balanced, target_version="1.9.14.0")
    assert shd_archive.read_shd(bal_data)["000_ODU-BAL"]["UnitObject"]["m_strUnitModelName"] == "RPUW082X9V"
    # A06 스냅샷처럼 targetKey, segmentKey가 섞이고 indoor에 children 키가 없어도 통과한다
    data = jobs.render_export(_single_indoor_snapshot(targetKey="idu-1", segmentKey="seg-1"), target_version="1.9.14.0")
    assert shd_archive.read_shd(data)["000_ODU-1"]["UnitObject"]["m_strUnitModelName"] == "RPUW082X9V"


@pytest.mark.parametrize("snapshot", [
    _single_indoor_snapshot(odu="UNKNOWN_ODU"),
    _single_indoor_snapshot(idu="RNW0721C2S"),
    _single_indoor_snapshot(odu="RNW072PA2S"),          # 실내기 모델을 실외기 자리에
    _single_indoor_snapshot(idu="RPUW082X9V"),          # 실외기 모델을 실내기 자리에
    _single_indoor_snapshot(odu=" RPUW082X9V "),        # 앞뒤 공백(Catalog.java는 글자 그대로 대조)
    _single_indoor_snapshot(idu="rnw072pa2s"),          # 소문자
    _single_indoor_snapshot(odu=""),
    _single_indoor_snapshot(odu=None),
    _single_indoor_snapshot(idu=""),
    _single_indoor_snapshot(idu=None),
], ids=["unknown_odu", "unknown_idu", "idu_in_odu", "odu_in_idu", "odu_space",
        "idu_lower", "empty_odu", "none_odu", "empty_idu", "none_idu"])
def test_unsupported_or_mismatched_model_raises_shd_model_unsupported(snapshot):
    with pytest.raises(jobs.JobError) as exc:
        jobs.render_export(snapshot, target_version="1.9.14.0")
    assert exc.value.code == "SHD_MODEL_UNSUPPORTED"


def test_draft_requires_consent_and_import_evidence():
    cat = export_catalog.load_export_catalog()
    assert len(cat.drafts) == 23
    assert cat.drafts <= cat.ratings.keys()
    for model, kind in cat.drafts:
        assert not (cat.indoors[model] if kind == "INDOOR_UNIT" else cat.outdoors[model].verified)
    snap = _single_indoor_snapshot("RPUW181X9H", "RNW1101A2S")
    for value in (False, None, 1, "true"):
        with pytest.raises(jobs.JobError, match="SHD") as exc:
            jobs.render_export(dict(snap, draftAcknowledged=value))
        assert exc.value.code == "SHD_MODEL_UNSUPPORTED"
    snap["draftAcknowledged"] = True
    parsed = shd_archive.read_shd(jobs.render_export(snap))
    assert parsed["000_ODU-1"]["m_fTotalIndoorPower"] == pytest.approx(0.076)
    snap["outdoor"]["model"] = "RP-W321X9H"
    with pytest.raises(jobs.JobError) as exc:
        jobs.render_export(snap)
    assert exc.value.code == "SHD_MODEL_UNSUPPORTED"


def test_unverified_series_outdoor_raises_shd_model_unsupported(tmp_path):
    payload = _sample_catalog()
    payload["models"][0]["shdVerified"] = False
    cat = export_catalog.load_export_catalog(_write_catalog(tmp_path / "unverified.json", payload))
    with pytest.raises(jobs.JobError) as exc:
        jobs.render_export(_single_indoor_snapshot(), target_version="1.9.14.0", catalog=cat)
    assert exc.value.code == "SHD_MODEL_UNSUPPORTED"
    assert "LATS에서 확인하지 않아" in str(exc.value)


def test_unverified_indoor_raises_shd_model_unsupported(tmp_path):
    payload = _sample_catalog()
    payload["models"][2]["shdVerified"] = False
    cat = export_catalog.load_export_catalog(_write_catalog(tmp_path / "unverified.json", payload))
    ok = jobs.render_export(_single_indoor_snapshot(), target_version="1.9.14.0", catalog=cat)
    assert ok
    with pytest.raises(jobs.JobError) as exc:
        jobs.render_export(_single_indoor_snapshot(idu="RNW100PA2S"), target_version="1.9.14.0", catalog=cat)
    assert exc.value.code == "SHD_MODEL_UNSUPPORTED"
    assert "LATS에서 확인하지 않아" in str(exc.value)


def test_real_catalog_blocks_every_non_suggest_model_but_keeps_existing_ones():
    raw = json.loads(export_catalog.CATALOG_PATH.read_text(encoding="utf-8"))
    cat = export_catalog.load_export_catalog()
    added = [m for m in raw["models"] if not m["suggest"]]
    assert len(added) == 648
    for m in added:
        assert m["shdVerified"] is False, m["model"]
        verified = cat.indoors[m["model"]] if m["kind"] == "INDOOR_UNIT" else cat.outdoors[m["model"]].verified
        assert verified is False, m["model"]
        snapshot = (_single_indoor_snapshot(idu=m["model"]) if m["kind"] == "INDOOR_UNIT"
                    else _single_indoor_snapshot(odu=m["model"]))
        with pytest.raises(jobs.JobError) as exc:
            export_catalog.validate_snapshot_models(snapshot, cat)
        assert exc.value.code == "SHD_MODEL_UNSUPPORTED", m["model"]
    # 출력 전체 경로는 종류별 대표 하나로 확인한다
    for kind, snapshot in (("INDOOR_UNIT", lambda n: _single_indoor_snapshot(idu=n)),
                           ("OUTDOOR_UNIT", lambda n: _single_indoor_snapshot(odu=n))):
        name = next(m["model"] for m in added if m["kind"] == kind)
        with pytest.raises(jobs.JobError) as exc:
            jobs.render_export(snapshot(name), target_version="1.9.14.0")
        assert exc.value.code == "SHD_MODEL_UNSUPPORTED"
    assert jobs.render_export(_single_indoor_snapshot(), target_version="1.9.14.0")


@pytest.mark.parametrize("unit_id", ["DODU_1031", "MODU_1031"])
def test_dodu_outdoor_is_allowed_unverified_and_rejected_when_verified(tmp_path, unit_id):
    payload = _sample_catalog()
    payload["models"][0].update({"shdUnitId": unit_id, "shdVerified": False})
    cat = export_catalog.load_export_catalog(_write_catalog(tmp_path / "models.json", payload))
    assert cat.has("RPUW082X9V", "OUTDOOR_UNIT")
    with pytest.raises(jobs.JobError) as exc:
        jobs.render_export(_single_indoor_snapshot(), target_version="1.9.14.0", catalog=cat)
    assert exc.value.code == "SHD_MODEL_UNSUPPORTED"


@pytest.mark.parametrize("odu,combination,unit_id,type_code", [
    ("RP-W26FX9V", "RPUW14FX9V,RPUW12JX9V", "MODU_2154", 150),    # 여러 모듈, SUPER 5
    ("RPUW122X9V", "RPUW122X9V", "MODU_1393", 147),               # 한 모듈, 틀과 ID가 다른 모델
])
def test_render_export_writes_catalog_outdoor_values(odu, combination, unit_id, type_code):
    data = jobs.render_export(_single_indoor_snapshot(odu=odu), target_version="1.9.14.0")
    system = shd_archive.read_shd(data)["000_ODU-1"]
    unit = system["UnitObject"]
    assert (unit["m_sCOMBINATION"], unit["m_strUnitID"]) == (combination, unit_id)
    assert (system["m_iODUType"], unit["m_iCheckCode"]) == (type_code, type_code)
    indoor = next(iter(unit["Child"].values()))
    assert indoor["m_iCheckCode"] == type_code
    assert next(iter(indoor["Child"].values()))["m_iCheckCode"] == type_code


def test_ghp_model_checked_in_lats_is_accepted_by_real_catalog():
    """종류 148(GHP LNG)은 2026-12-11 LATS에서 System Check를 마쳐 SHD를 만든다. 확인하지 않은 종류는 표본 카탈로그 시험이 본다"""
    data = jobs.render_export(_single_indoor_snapshot(odu="GP-W450B9S"), target_version="1.9.14.0")
    system = shd_archive.read_shd(data)["000_ODU-1"]
    assert (system["m_iODUType"], system["UnitObject"]["m_sCOMBINATION"]) == (148, "GPUW200B9S,GPUW250B9S")


@pytest.mark.parametrize("bad_snapshot", [
    None,
    {"system_name": "ODU-1", "outdoor": None, "root": None},
    _single_indoor_snapshot(odu=123),
    _single_indoor_snapshot(idu=["RNW072PA2S"]),
    _single_indoor_snapshot(children=None),
    _single_indoor_snapshot(children={"0": {}}),
    _single_indoor_snapshot(children=[{"type": "INDOOR", "model": "RNW072PA2S", "pipe": {"real_m": 1.0, "elbows": 0}}]),
    {"system_name": "ODU-1", "outdoor": {"model": "RPUW082X9V"}, "root": {"type": "HEADER", "pipe": {"real_m": 1.0, "elbows": 0}}},
    {"system_name": "ODU-1", "outdoor": {"model": "RPUW082X9V"},
     "root": {"type": "INDOOR", "model": "RNW072PA2S", "pipe": {"real_m": -1.0, "elbows": 0}}},
], ids=["not_dict", "null_outdoor", "int_odu_model", "list_idu_model", "null_children",
        "dict_children", "indoor_with_child", "header_type", "negative_pipe"])
def test_invalid_snapshot_structure_or_values_raise_shd_invalid_snapshot(bad_snapshot):
    with pytest.raises(jobs.JobError) as exc:
        jobs.render_export(bad_snapshot, target_version="1.9.14.0")
    assert exc.value.code == "SHD_INVALID_SNAPSHOT"


def test_write_shd_value_error_raises_shd_invalid_snapshot(monkeypatch):
    monkeypatch.setattr(jobs, "write_shd", lambda tree: (_ for _ in ()).throw(ValueError("문자열이 너무 김")))
    with pytest.raises(jobs.JobError) as exc:
        jobs.render_export(skeleton.SNAPSHOT, target_version="1.9.14.0")
    assert exc.value.code == "SHD_INVALID_SNAPSHOT"


def test_target_version_mismatch_raises_job_error():
    with pytest.raises(jobs.JobError) as exc:
        jobs.render_export(skeleton.SNAPSHOT, target_version="1.9.13.0")
    assert exc.value.code == "TARGET_VERSION_MISMATCH"


# ---------- 역읽기 형식 확인과 값 대조 (T13 워커 부분) ----------

@pytest.mark.parametrize(("bad_bytes", "detail"), [
    (b'{"ProjectInfo": {}, "000_Multi V 1": {}}', "JSON 내용"),
    (b'   \n {"a": 1}', "JSON 내용"),
    (b'\xef\xbb\xbf{"a": 1}', "JSON 내용"),
    (shd_archive.write_shdx(shd_tree.build_tree(skeleton.SNAPSHOT)), "JSON 내용"),
    (b"", "첫 4바이트"),
    (b"\xff\xfe\xff\x08bad", "첫 4바이트"),
    (shd_archive.write_shd(shd_tree.build_tree(skeleton.SNAPSHOT))[:-1], "잘림"),
    (shd_archive.write_shd(shd_tree.build_tree(skeleton.SNAPSHOT)) + b"\x00", "바이트가 남음"),
], ids=["json", "spaced_json", "bom_json", "shdx", "empty", "bad_magic", "truncated", "trailing"])
def test_render_export_rejects_bad_format_with_format_stage(monkeypatch, bad_bytes, detail):
    monkeypatch.setattr(jobs, "write_shd", lambda tree: bad_bytes)
    with pytest.raises(jobs.JobError) as exc:
        jobs.render_export(skeleton.SNAPSHOT, target_version="1.9.14.0")
    assert exc.value.code == "SHD_READBACK_MISMATCH"
    assert "형식 확인" in str(exc.value)
    assert detail in str(exc.value)


def test_verify_tree_roundtrip_handles_room_without_child_and_default_fields():
    tree = shd_tree.build_tree(skeleton.SNAPSHOT)
    # 원본 ROOM에는 Child 키가 없고 원본 실외기에는 _f544가 없다(writer가 2.2 기본값을 채운다)
    odu = tree["000_Multi V 1"]["UnitObject"]
    assert "_f544" not in odu
    room = next(iter(next(iter(odu["Child"].values()))["Child"].values()))["Child"]["0_"]
    assert "Child" not in room
    back = shd_archive.read_shd(shd_archive.write_shd(tree))
    assert back["000_Multi V 1"]["UnitObject"]["_f544"] == pytest.approx(2.2, abs=1e-6)
    shd_archive.verify_tree(tree, back)


def _mutated_bytes(mutate_tree):
    other = shd_tree.build_tree(skeleton.SNAPSHOT, **export_catalog.load_export_catalog().build_kwargs("RPUW082X9V"))
    mutate_tree(other)
    return shd_archive.write_shd(other)


@pytest.mark.parametrize("mutate", [
    lambda t: t["ProjectInfo"].update(m_strPJTPath="C:\\Users\\leak"),
    lambda t: t["000_Multi V 1"]["UnitObject"].update(m_strUnitModelName="RPUW102X9V"),
    lambda t: next(iter(next(iter(t["000_Multi V 1"]["UnitObject"]["Child"].values()))["Child"].values())).update(
        m_strUnitModelName="RNW072PA2S"),
    lambda t: next(iter(t["000_Multi V 1"]["UnitObject"]["Child"].values()))["Pipe"].update(m_fRealPipeLength=99.5),
    lambda t: next(iter(t["000_Multi V 1"]["UnitObject"]["Child"].values()))["Pipe"].update(m_dElbowCount=9),
    lambda t: next(iter(t["000_Multi V 1"]["UnitObject"]["Child"].values())).update(m_fHeightDiff=-7.5),
    lambda t: next(iter(next(iter(t["000_Multi V 1"]["UnitObject"]["Child"].values()))["Child"].values())).update(
        m_iHeightDiv=1),
    lambda t: next(iter(t["000_Multi V 1"]["UnitObject"]["Child"].values())).update(m_strLiquidDiameter="12.70"),
    lambda t: next(iter(t["000_Multi V 1"]["UnitObject"]["Child"].values())).update(m_strGasDiameter="22.20"),
    lambda t: t["000_Multi V 1"].update(m_sSystemName="Other"),
    lambda t: t["000_Multi V 1"].update(m_fTotalIndoorPower=0.138),
    lambda t: t["000_Multi V 1"]["UnitObject"].update(_f544=9.9),
], ids=["pjt_path", "odu_model", "idu_model", "real_m", "elbows", "height_diff", "indoor_direction",
        "liquid_dia", "gas_dia", "system_name", "indoor_power", "default_f544"])
def test_render_export_rejects_mismatched_values_with_value_stage(monkeypatch, mutate):
    different_shd = _mutated_bytes(mutate)
    monkeypatch.setattr(jobs, "write_shd", lambda tree: different_shd)
    with pytest.raises(jobs.JobError) as exc:
        jobs.render_export(skeleton.SNAPSHOT, target_version="1.9.14.0")
    assert exc.value.code == "SHD_READBACK_MISMATCH"
    assert "값 대조" in str(exc.value)


def test_render_export_rejects_child_count_difference(monkeypatch):
    # 1) 유효한 .shd에서 ProjectInfo와 계통과 상위 유닛은 같고 첫 분기관의 자식 하나만 줄어든 경우
    fewer = shd_archive.read_shd(jobs.render_export(skeleton.SNAPSHOT))
    first_branch = next(iter(fewer["000_Multi V 1"]["UnitObject"]["Child"].values()))
    last_child_key = sorted(first_branch["Child"], key=lambda k: int(k.split("_", 1)[0]))[-1]
    del first_branch["Child"][last_child_key]
    first_branch["m_dChildCount"] = len(first_branch["Child"])
    other_shd = shd_archive.write_shd(fewer)
    with monkeypatch.context() as mp:
        mp.setattr(jobs, "write_shd", lambda tree: other_shd)
        with pytest.raises(jobs.JobError) as exc:
            jobs.render_export(skeleton.SNAPSHOT, target_version="1.9.14.0")
    assert exc.value.code == "SHD_READBACK_MISMATCH"
    assert "값 대조" in str(exc.value)
    assert "m_dChildCount" in str(exc.value)

    # 2) m_dChildCount는 같지만 복원 트리의 Child 맵에서 자식 하나가 빠진 경우(verify_tree 자식 수 비교 직접 검증)
    real_read = shd_archive.read_shd

    def dropped_child_read(data):
        back = copy.deepcopy(real_read(data))
        branch = next(iter(back["000_Multi V 1"]["UnitObject"]["Child"].values()))
        branch["Child"].pop(sorted(branch["Child"], key=lambda k: int(k.split("_", 1)[0]))[-1])
        return back

    with monkeypatch.context() as mp:
        mp.setattr(jobs, "read_shd", dropped_child_read)
        with pytest.raises(jobs.JobError) as exc:
            jobs.render_export(skeleton.SNAPSHOT, target_version="1.9.14.0")
    assert exc.value.code == "SHD_READBACK_MISMATCH"
    assert "값 대조" in str(exc.value)
    assert "자식 수 불일치" in str(exc.value)


@pytest.mark.parametrize("corrupt_back", [
    lambda b: b.pop("ProjectInfo"),
    lambda b: b["000_Multi V 1"].pop("UnitObject"),
    lambda b: b["000_Multi V 1"]["UnitObject"].pop("Pipe"),
    lambda b: b["000_Multi V 1"]["UnitObject"].pop("Child"),
    lambda b: b["000_Multi V 1"]["UnitObject"].pop("_f544"),
    lambda b: b["000_Multi V 1"]["UnitObject"].pop("Accessories"),
    lambda b: b.__setitem__(0, b.pop("000_Multi V 1")),
    lambda b: b["000_Multi V 1"]["UnitObject"]["Child"].__setitem__(0, {}),
], ids=["no_project", "no_unit", "no_pipe", "no_child", "no_default_f544", "no_accessories",
        "int_system_key", "int_child_key"])
def test_verify_tree_missing_structure_raises_shd_format_error_not_key_error(monkeypatch, corrupt_back):
    real_read = shd_archive.read_shd

    def broken_read(data):
        back = copy.deepcopy(real_read(data))
        corrupt_back(back)
        return back

    monkeypatch.setattr(jobs, "read_shd", broken_read)
    with pytest.raises(jobs.JobError) as exc:
        jobs.render_export(skeleton.SNAPSHOT, target_version="1.9.14.0")
    assert exc.value.code == "SHD_READBACK_MISMATCH"
    assert "값 대조" in str(exc.value)


# ---------- 업로드 클라이언트 설정 ----------

def test_storage_upload_client_disables_sdk_retries_and_sets_timeouts(monkeypatch):
    monkeypatch.setenv("S3_BUCKET", "test-bucket")
    monkeypatch.setenv("S3_REGION", "ap-northeast-2")
    monkeypatch.setenv("S3_ACCESS_KEY", "test")
    monkeypatch.setenv("S3_SECRET_KEY", "test")
    monkeypatch.delenv("S3_ENDPOINT", raising=False)
    storage = jobs.Storage()
    cfg = storage.upload_client.meta.config
    assert cfg.connect_timeout == 10
    assert cfg.read_timeout == 30
    assert cfg.retries["total_max_attempts"] == 1
