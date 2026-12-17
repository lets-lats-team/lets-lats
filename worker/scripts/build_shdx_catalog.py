"""LATS_MultiV.json 경로를 받아 검사 후 SHDX 대조에 필요한 값만 추린다."""
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VERSION = "1.9.14.0"
# 추출본에는 LATS 버전이 없어 실측에 쓴 파일과 동일한지 확인한다.
SOURCE_SHA256 = "b27a628fb11cd7d8b1de7c88c04f98bb18150a7776c5ac2b27d35ad96518150b"


def unique(rows, field="ID"):
    result = {}
    for row in rows:
        key = row[field]
        if not key or key in result:
            raise ValueError(f"{field} 누락 또는 중복 {key}")
        result[key] = row
    return result


def build(catalog, tables):
    if catalog["latsVersion"] != VERSION:
        raise ValueError("카탈로그 버전 불일치")

    def rows(name):
        return tables["LATS_MULTIV_" + name]["rows"]

    codes = unique((r for r in rows("CODE") if r["ID_NAME"] == "cODUType"), "CODE")
    parts = unique(rows("ACCESSARY"))
    pipes = {i: [float(r["LIQUID_SI"]), *map(float, r["GAS_SI"].split(":"))]
             for i, r in unique(rows("DIAMETER")).items()
             if re.fullmatch(r"\d+(?:\.\d+)?", r["LIQUID_SI"])
             and re.fullmatch(r"\d+(?:\.\d+)?(?::\d+(?:\.\d+)?)?", r["GAS_SI"])}
    rates = unique((r for r in rows("ADDREF") if r["TYPE_REFRIGERANT"] == "2"), "LIQ_DIA")
    branches = {}
    for ident, row in unique(rows("BRANCH_NEW")).items():
        if row["MODEL"] not in {"PBL-1601H2", "PBL-3501H2", "PBL-7001H2", "PBL-8701H2"}:
            continue
        branches[ident] = dict(model=row["MODEL"], ports=[
            [list(map(float, row[k + port].split("/"))) for k in ("LIQUID_", "GAS_")]
            for port in ("LEFT", "RIGHT1", "RIGHT2")])

    result = dict(version=VERSION, pipes=pipes, branches=branches,
                  rates={k: float(r["ADD_REFRIGERANT"]) for k, r in rates.items()},
                  indoor={}, outdoor={})
    models = unique((m for m in catalog["models"] if m.get("shdVerified") or m.get("shdDraft")), "model")
    seen = set()
    for kind in ("IDU", "ODU"):
        indoor = kind == "IDU"
        for r in rows(kind):
            name = r["MODEL"]
            m = models.get(name)
            if not m or r["TYPE_" + kind] != str(m["typeCode"]) or indoor != (m["kind"] == "INDOOR_UNIT"):
                continue
            region = "9" if m["shdVerified"] else "1"
            if indoor and region not in r["LOCATION"].split("/"):
                continue
            if not indoor and (codes[r["TYPE_ODU"]]["REGION"] != region or r["ID"] != m["shdUnitId"]):
                raise ValueError(f"{name} 지역 또는 실외기 ID 불일치")
            if r["REFRIGERANT"] != "2" or abs(float(r["NOMINAL_CAPACITY"]) - m["coolingKw"]) > 1e-6:
                raise ValueError(f"{name} 냉매 또는 용량 불일치")
            if not r["ID"] or r["ID"] in seen or name in result["indoor"] or name in result["outdoor"]:
                raise ValueError(f"{name} 모델 또는 ID 중복")
            seen.add(r["ID"])
            defaults = [parts[i] for i in r["DEFAULT_ACCESSARY"].split("/") if i]
            unit = dict(id=r["ID"], kw=m["coolingKw"],
                        parts={p["Name_Model"]: int(p["BasicCount"]) for p in defaults})
            if indoor:
                for key, field in (("power", "RATED_POWER"), ("current", "FLA"), ("cf", "CF")):
                    unit[key] = float(r[field]) if r[field] else None
                result["indoor"][name] = unit
            else:
                unit.update(code=m["typeCode"], normal=int(r["DIAMETER"]), large=int(r["DIAMETER_INCREASED"]),
                            threshold=float(r["LENGTH_INCREASED_DIAMETER"]), count=int(r["NUM_IDU"]),
                            low=float(r["MIN_COMBI_POWERRATE"]), high=float(r["MAX_COMBI_POWERRATE"]),
                            total=float(r["TOTAL_LENGTH"]), longest=float(r["REAL_LONGEST_LENGTH"]),
                            equivalent=float(r["LONGEST_LENGTH"]), after=float(r["LONGEST_LENGTH_FROM_BR"]),
                            above=float(r["ODU_IDU_ABOVE_HEIGHT"]), below=float(r["ODU_IDU_BELOW_HEIGHT"]),
                            spread=float(r["IDU_IDU_HEIGHT"]))
                result["outdoor"][name] = unit
    if len(seen) != len(models):
        raise ValueError("출력 대상 모델 누락")
    return result


if __name__ == "__main__":
    source = Path(sys.argv[1]).read_bytes()
    if hashlib.sha256(source).hexdigest() != SOURCE_SHA256:
        sys.exit("실측에 쓴 전체 추출본과 다릅니다. 버전과 기준값을 확인하세요.")
    base = ROOT / f"catalog/lats-{VERSION}-models.json"
    data = build(json.loads(base.read_bytes()), json.loads(source)["tables"])
    output = ROOT / "web/src/lib/shdxCatalog.json"
    text = json.dumps(data, ensure_ascii=False, allow_nan=False, sort_keys=True)
    output.write_text(text.replace('}, "', '},\n"') + "\n", encoding="utf8")
    print(len(data["indoor"]), len(data["outdoor"]), len(data["branches"]))
