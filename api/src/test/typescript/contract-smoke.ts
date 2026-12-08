// openapi.json에서 만든 타입이 판별 유니온과 오류 본문을 제대로 표현하는지 확인한다. CI가 tsc --strict로 컴파일한다.
import type { components, paths } from "./api";

type Schemas = components["schemas"];
type AnalysisView = paths["/api/analyses/{analysisId}"]["get"]["responses"][200]["content"]["application/json"];

// 응답이 unknown으로 퇴화했으면 여기서 컴파일이 실패한다
const view: AnalysisView = {} as Schemas["AnalysisView"];
const state: Schemas["AnalysisState"] = view.state;
const preview: Schemas["Preview"] | null | undefined = view.preview;

function describe(value: Schemas["ReviewValue"]): string {
  switch (value.valueType) {
    case "SEGMENT_LENGTH":
      return `${value.lengthKind} ${value.lengthM ?? "-"} m, 엘보 ${value.elbowCount ?? "-"}`;
    case "SEGMENT_DIAMETER":
      return `${value.liquidMm ?? "-"}/${value.gasMm ?? "-"} mm`;
    case "EQUIPMENT":
      return `${value.elementKind} ${value.model ?? "-"}`;
    default:
      return value.valueType;
  }
}

// 실제 필드의 nullable 참조에서도 valueType으로 좁혀져야 한다(allOf로 감싸면 Omit이 되어 여기서 실패한다)
function adoptedLength(item: Schemas["ReviewItem"]): number | null | undefined {
  const adopted = item.adopted;
  if (adopted?.valueType === "SEGMENT_LENGTH") {
    return adopted.lengthM;
  }
  return null;
}

// action으로 좁히면 EDIT은 value가 필수, HOLD에는 value가 없어야 한다
function changeValue(change: Schemas["ReviewChange"]): string {
  switch (change.action) {
    case "EDIT":
      return describe(change.value);
    case "CONFIRM":
      return change.value == null ? "-" : describe(change.value);
    case "HOLD":
      return change.reason;
  }
}

// SHD 요청에는 targetVersion이 필수다
const shd: Schemas["CreateExportRequest"] = {
  format: "SHD", systemKey: "OAC-1", reviewVersion: 1, targetVersion: "1.9.14.0", requestId: "x",
};

// A08 요청의 checks에서는 extra를 생략할 수 있다
const passed: Schemas["CheckStep"] = { result: "PASS" };
const checksWithoutExtra: Schemas["LatsChecksInput"] = { shdImport: passed, valueMatch: passed, hvcReopen: passed, systemCheck: passed };

function candidate(layer: Schemas["Layer"]): string {
  return layer.aiCandidate?.role ?? "-";
}

function documentOf(ref: Schemas["SourceRef"]): string | null | undefined {
  return ref.documentId;
}

function where(ref: Schemas["SourceRef"]): string {
  switch (ref.kind) {
    case "CAD":
      return `${ref.layer} ${ref.handle} (${ref.x}, ${ref.y} ${ref.unit})`;
    case "MANUAL":
      return ref.note;
    default:
      return ref.kind;
  }
}

function problemCode(p: Schemas["Problem"]): string {
  return p.code + (p.currentReviewVersion ?? "");
}

export { state, preview, describe, adoptedLength, changeValue, shd, checksWithoutExtra, candidate, documentOf, where, problemCode };
