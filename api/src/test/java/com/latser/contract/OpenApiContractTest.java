package com.latser.contract;

import com.latser.common.Examples;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.TestInstance;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.context.annotation.Import;
import com.latser.TestcontainersConfiguration;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.test.web.servlet.MockMvc;
import tools.jackson.core.util.DefaultIndenter;
import tools.jackson.core.util.DefaultPrettyPrinter;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import java.util.TreeSet;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * API 계약(openapi.json)을 만들고 설계(runs/API-01/plan.md 2장, 4~6장)와 맞는지 확인한다.
 * 이 시험이 api/openapi.json을 다시 쓰고, CI는 저장소 파일과 다르면 실패한다.
 */
@SpringBootTest
@Import(TestcontainersConfiguration.class)
@AutoConfigureMockMvc
@TestInstance(TestInstance.Lifecycle.PER_CLASS)
class OpenApiContractTest {

    static final Path CONTRACT_FILE = Path.of("openapi.json");
    static final JsonMapper JSON = JsonMapper.builder().build();

    @Autowired
    MockMvc mvc;

    JsonNode doc;
    JsonNode schemas;

    @BeforeAll
    void writeContract() throws Exception {
        String body = mvc.perform(get("/v3/api-docs")).andExpect(status().isOk())
                .andReturn().getResponse().getContentAsString(StandardCharsets.UTF_8);
        doc = JSON.readTree(body);
        schemas = doc.path("components").path("schemas");
        DefaultIndenter lf = new DefaultIndenter("  ", "\n");
        String pretty = JSON.writer().with(new DefaultPrettyPrinter().withObjectIndenter(lf).withArrayIndenter(lf))
                .writeValueAsString(doc) + "\n";
        Files.writeString(CONTRACT_FILE, pretty, StandardCharsets.UTF_8);
    }

    @Test
    void topologyHintsInputAllowsOptionalAndOutputRequiresArrays() {
        JsonNode input = schemas.path("TopologyHintsInput");
        assertThat(strings(input.path("required"))).doesNotContain("links", "units", "excludedAutoLinks");
        assertThat(isNullable(prop("TopologyHintsInput", "links"))).isTrue();
        assertThat(isNullable(prop("TopologyHintsInput", "units"))).isTrue();
        assertThat(isNullable(prop("TopologyHintsInput", "excludedAutoLinks"))).isTrue();

        JsonNode output = schemas.path("TopologyHints");
        assertThat(strings(output.path("required"))).contains("links", "units");
        assertThat(isNullable(prop("TopologyHints", "links"))).isFalse();
        assertThat(isNullable(prop("TopologyHints", "units"))).isFalse();

        JsonNode pointItem = prop("TopologyPipe", "points").path("items");
        assertThat(number(pointItem, "minItems")).isEqualTo(2);
        assertThat(number(pointItem, "maxItems")).isEqualTo(2);
    }

    @Test
    void fileUsesLfOnly() throws Exception {
        assertThat(Files.readString(CONTRACT_FILE, StandardCharsets.UTF_8)).doesNotContain("\r");
    }

    @Test
    void pathsMethodsAndResponseCodes() {
        Map<String, Set<String>> expected = new TreeMap<>(Map.ofEntries(
                Map.entry("POST /api/projects", Set.of("201", "400", "401", "403", "415")),
                Map.entry("GET /api/projects", Set.of("200", "400", "401")),
                Map.entry("GET /api/projects/{projectId}", Set.of("200", "401", "403", "404")),
                Map.entry("DELETE /api/projects/{projectId}", Set.of("204", "401", "403", "404", "409", "503")),
                Map.entry("POST /api/projects/{projectId}/uploads", Set.of("200", "400", "401", "403", "404", "415")),
                Map.entry("POST /api/projects/{projectId}/documents", Set.of("201", "400", "401", "403", "404", "409", "415")),
                Map.entry("DELETE /api/projects/{projectId}/documents/{documentId}", Set.of("204", "401", "403", "404", "409", "503")),
                Map.entry("POST /api/projects/{projectId}/analyses", Set.of("202", "400", "401", "403", "404", "409", "415")),
                Map.entry("GET /api/analyses/{analysisId}", Set.of("200", "400", "401", "403", "404")),
                Map.entry("GET /api/analyses/{analysisId}/topology", Set.of("200", "401", "403", "404", "409")),
                Map.entry("GET /api/analyses/{analysisId}/background", Set.of("200", "401", "403", "404", "409")),
                Map.entry("PATCH /api/analyses/{analysisId}/reviews", Set.of("200", "400", "401", "403", "404", "409", "415")),
                Map.entry("POST /api/analyses/{analysisId}/exports", Set.of("202", "400", "401", "403", "404", "409", "415", "422")),
                Map.entry("GET /api/catalog/models", Set.of("200", "401")),
                Map.entry("GET /api/exports/{exportId}", Set.of("200", "401", "403", "404")),
                Map.entry("GET /api/exports/{exportId}/comparison", Set.of("200", "401", "403", "404")),
                Map.entry("GET /api/exports/{exportId}/file", Set.of("200", "401", "403", "404", "409", "503")),
                Map.entry("POST /api/exports/{exportId}/download-confirmation", Set.of("204", "400", "401", "403", "404", "409", "415")),
                Map.entry("POST /api/exports/{exportId}/lats-checks", Set.of("201", "400", "401", "403", "404", "409", "415")),
                Map.entry("POST /api/auth/signup", Set.of("201", "400", "403", "409", "415")),
                Map.entry("POST /api/auth/login", Set.of("200", "400", "401", "415")),
                Map.entry("POST /api/auth/logout", Set.of("204", "401", "403")),
                Map.entry("GET /api/auth/me", Set.of("200", "401"))));

        Map<String, Set<String>> actual = new TreeMap<>();
        doc.path("paths").properties().forEach(path -> path.getValue().properties().forEach(op -> {
            Set<String> codes = new TreeSet<>();
            op.getValue().path("responses").propertyNames().forEach(codes::add);
            actual.put(op.getKey().toUpperCase() + " " + path.getKey(), codes);
        }));
        assertThat(actual).isEqualTo(expected);
    }

    @Test
    void errorResponsesUseProblemSchemaWithCodeExamples() {
        doc.path("paths").forEach(path -> path.forEach(op -> op.path("responses").properties().forEach(r -> {
            if (r.getKey().startsWith("4")) {
                JsonNode media = r.getValue().path("content").path("application/problem+json");
                assertThat(media.path("schema").path("$ref").asString()).isEqualTo("#/components/schemas/Problem");
                assertThat(media.path("examples").isEmpty()).as("오류 예시 " + r.getKey()).isFalse();
                media.path("examples").forEach(ex -> assertThat(ex.path("value").path("code").asString()).isNotBlank());
            }
        })));
        JsonNode shd = doc.at("/paths/~1api~1analyses~1{analysisId}~1exports/post/responses/422/content/application~1problem+json/examples"
                + "/SHD_REQUIRED_UNCONFIRMED/value");
        assertThat(shd.path("items").isArray()).isTrue();
    }

    /** 계획 6장 표와 같은지 본다. 본문이 있는 연산에는 UNSUPPORTED_CONTENT_TYPE이 더해진다. 예시 하나가 빠지거나 늘어도 실패한다. */
    @Test
    void errorCodesPerOperationAndInstance() {
        String body = "UNSUPPORTED_CONTENT_TYPE";
        String csrf = "CSRF_TOKEN_INVALID";
        Map<String, Set<String>> expected = new TreeMap<>(Map.ofEntries(
                Map.entry("POST /api/projects", Set.of("VALIDATION_FAILED", "UNAUTHENTICATED", body, csrf)),
                Map.entry("GET /api/projects", Set.of("VALIDATION_FAILED", "UNAUTHENTICATED")),
                Map.entry("GET /api/projects/{projectId}", Set.of("UNAUTHENTICATED", "FORBIDDEN", "NOT_FOUND")),
                Map.entry("DELETE /api/projects/{projectId}", Set.of("UNAUTHENTICATED", "FORBIDDEN", "NOT_FOUND", "PROJECT_BUSY",
                        "STORAGE_DELETE_FAILED", csrf)),
                Map.entry("POST /api/projects/{projectId}/uploads", Set.of("VALIDATION_FAILED", "UNAUTHENTICATED", "FORBIDDEN",
                        "NOT_FOUND", "UNSUPPORTED_MEDIA_TYPE", body, csrf)),
                Map.entry("POST /api/projects/{projectId}/documents", Set.of("VALIDATION_FAILED", "UNAUTHENTICATED", "FORBIDDEN",
                        "NOT_FOUND", "IDEMPOTENCY_CONFLICT", "UNSUPPORTED_MEDIA_TYPE", body, csrf)),
                Map.entry("DELETE /api/projects/{projectId}/documents/{documentId}", Set.of("UNAUTHENTICATED", "FORBIDDEN", "NOT_FOUND",
                        "DOCUMENT_IN_USE", "STORAGE_DELETE_FAILED", csrf)),
                Map.entry("POST /api/projects/{projectId}/analyses", Set.of("VALIDATION_FAILED", "UNAUTHENTICATED", "FORBIDDEN",
                        "NOT_FOUND", "IDEMPOTENCY_CONFLICT", body, csrf)),
                Map.entry("GET /api/analyses/{analysisId}", Set.of("VALIDATION_FAILED", "UNAUTHENTICATED", "FORBIDDEN", "NOT_FOUND")),
                Map.entry("GET /api/analyses/{analysisId}/topology", Set.of("UNAUTHENTICATED", "FORBIDDEN", "NOT_FOUND",
                        "ANALYSIS_NOT_READY")),
                Map.entry("GET /api/analyses/{analysisId}/background", Set.of("UNAUTHENTICATED", "FORBIDDEN", "NOT_FOUND",
                        "BACKGROUND_NOT_FOUND", "ANALYSIS_NOT_READY")),
                Map.entry("PATCH /api/analyses/{analysisId}/reviews", Set.of("VALIDATION_FAILED", "UNAUTHENTICATED", "FORBIDDEN",
                        "NOT_FOUND", "REVIEW_VERSION_CONFLICT", "ANALYSIS_NOT_READY", body, csrf)),
                Map.entry("POST /api/analyses/{analysisId}/exports", Set.of("VALIDATION_FAILED", "UNAUTHENTICATED", "FORBIDDEN",
                        "NOT_FOUND", "IDEMPOTENCY_CONFLICT", "REVIEW_VERSION_CONFLICT", "ANALYSIS_NOT_READY",
                        "SHD_REQUIRED_UNCONFIRMED", "SHD_MODEL_UNSUPPORTED", "SHD_DRAFT_CONFIRMATION_REQUIRED", body, csrf)),
                Map.entry("GET /api/catalog/models", Set.of("UNAUTHENTICATED")),
                Map.entry("GET /api/exports/{exportId}", Set.of("UNAUTHENTICATED", "FORBIDDEN", "NOT_FOUND")),
                Map.entry("GET /api/exports/{exportId}/comparison", Set.of("UNAUTHENTICATED", "FORBIDDEN", "NOT_FOUND")),
                Map.entry("GET /api/exports/{exportId}/file", Set.of("UNAUTHENTICATED", "FORBIDDEN", "NOT_FOUND", "EXPORT_NOT_CHECKABLE", "STORAGE_DOWNLOAD_FAILED")),
                Map.entry("POST /api/exports/{exportId}/download-confirmation", Set.of("VALIDATION_FAILED", "CHECKSUM_MISMATCH",
                        "UNAUTHENTICATED", "FORBIDDEN", "NOT_FOUND", "EXPORT_NOT_CHECKABLE", body, csrf)),
                Map.entry("POST /api/exports/{exportId}/lats-checks", Set.of("VALIDATION_FAILED", "CHECKSUM_MISMATCH",
                        "TARGET_VERSION_MISMATCH", "UNAUTHENTICATED", "FORBIDDEN", "NOT_FOUND", "EXPORT_NOT_CHECKABLE", body, csrf)),
                Map.entry("POST /api/auth/signup", Set.of("VALIDATION_FAILED", "SIGNUP_CODE_INVALID", "LOGIN_ID_TAKEN", body)),
                Map.entry("POST /api/auth/login", Set.of("VALIDATION_FAILED", "LOGIN_FAILED", body)),
                Map.entry("POST /api/auth/logout", Set.of("UNAUTHENTICATED", csrf)),
                Map.entry("GET /api/auth/me", Set.of("UNAUTHENTICATED"))));
        Map<String, Set<String>> extensions = Map.of(
                "VALIDATION_FAILED", Set.of("errors"),
                "REVIEW_VERSION_CONFLICT", Set.of("currentReviewVersion"),
                "ANALYSIS_NOT_READY", Set.of("currentState"),
                "EXPORT_NOT_CHECKABLE", Set.of("currentState"),
                "UNSUPPORTED_MEDIA_TYPE", Set.of("allowedExtensions"),
                "TARGET_VERSION_MISMATCH", Set.of("expectedVersion"),
                "SHD_REQUIRED_UNCONFIRMED", Set.of("items"),
                "SHD_DRAFT_CONFIRMATION_REQUIRED", Set.of("items"),
                "SHD_MODEL_UNSUPPORTED", Set.of("items"));
        Set<String> base = Set.of("type", "title", "status", "detail", "instance", "code");
        // 계획 6장의 상태 코드. ErrorCode에서 읽지 않고 따로 적어 두어야 상태가 바뀐 것을 잡는다
        Map<String, String> statusOf = Map.ofEntries(
                Map.entry("VALIDATION_FAILED", "400"), Map.entry("CHECKSUM_MISMATCH", "400"),
                Map.entry("TARGET_VERSION_MISMATCH", "400"), Map.entry("UNAUTHENTICATED", "401"),
                Map.entry("FORBIDDEN", "403"), Map.entry("NOT_FOUND", "404"), Map.entry("BACKGROUND_NOT_FOUND", "404"),
                Map.entry("IDEMPOTENCY_CONFLICT", "409"), Map.entry("REVIEW_VERSION_CONFLICT", "409"),
                Map.entry("ANALYSIS_NOT_READY", "409"), Map.entry("EXPORT_NOT_CHECKABLE", "409"),
                Map.entry("UNSUPPORTED_MEDIA_TYPE", "415"), Map.entry("UNSUPPORTED_CONTENT_TYPE", "415"),
                Map.entry("SHD_REQUIRED_UNCONFIRMED", "422"), Map.entry("SHD_MODEL_UNSUPPORTED", "422"),
                Map.entry("SHD_DRAFT_CONFIRMATION_REQUIRED", "422"),
                Map.entry("LOGIN_FAILED", "401"), Map.entry("SIGNUP_CODE_INVALID", "403"),
                Map.entry("CSRF_TOKEN_INVALID", "403"), Map.entry("LOGIN_ID_TAKEN", "409"),
                Map.entry("PROJECT_BUSY", "409"), Map.entry("DOCUMENT_IN_USE", "409"), Map.entry("STORAGE_DELETE_FAILED", "503"),
                Map.entry("STORAGE_DOWNLOAD_FAILED", "503"));
        Map<String, Set<String>> expectedPairs = new TreeMap<>();
        expected.forEach((op, codes) -> expectedPairs.put(op, codes.stream()
                .map(c -> statusOf.get(c) + " " + c).collect(java.util.stream.Collectors.toCollection(TreeSet::new))));

        Map<String, Set<String>> actual = new TreeMap<>();
        doc.path("paths").properties().forEach(path -> path.getValue().properties().forEach(op -> {
            String where = op.getKey().toUpperCase() + " " + path.getKey();
            String instance = path.getKey().replace("{projectId}", Examples.PROJECT_ID)
                    .replace("{analysisId}", Examples.ANALYSIS_ID).replace("{exportId}", Examples.EXPORT_ID)
                    .replace("{documentId}", Examples.DOCUMENT_ID);
            Set<String> codes = new TreeSet<>();
            op.getValue().path("responses").properties().forEach(r -> r.getValue().path("content")
                    .path("application/problem+json").path("examples").properties().forEach(ex -> {
                        JsonNode value = ex.getValue().path("value");
                        String code = value.path("code").asString();
                        codes.add(r.getKey() + " " + code);
                        assertThat(value.path("status").asInt()).as(where + " " + code).isEqualTo(Integer.parseInt(r.getKey()));
                        assertThat(value.path("instance").asString()).as(where + " " + code + " instance").isEqualTo(instance);
                        Set<String> keys = new HashSet<>();
                        value.propertyNames().forEach(keys::add);
                        Set<String> want = new HashSet<>(base);
                        want.addAll(extensions.getOrDefault(code, Set.of()));
                        assertThat(keys).as(where + " " + code + " 필드").isEqualTo(want);
                    }));
            actual.put(where, codes);
        }));
        assertThat(actual).isEqualTo(expectedPairs);
    }

    @Test
    void enumValuesMatchSchemaAndPlan() {
        // DB CHECK 제약(schema-v2.sql)이 있는 10종
        Map<String, List<String>> expected = new TreeMap<>(Map.of(
                "DocumentRole", List.of("DRAWING", "BOQ", "SPEC", "NOTICE"),
                "AnalysisState", List.of("QUEUED", "RUNNING", "REVIEW", "FAILED"),
                "LayerRole", List.of("REFRIGERANT_PIPE", "DRAIN_PIPE", "BRANCH_FITTING", "UNIT_LABEL", "PIPE_TAG", "LEGEND_TABLE",
                        "DEMOLITION", "ROOM_NAME", "ARCH_BACKGROUND", "ANNOTATION", "TITLE_BLOCK", "UNKNOWN"),
                "ReviewItemKind", List.of("CAD_VALUE", "COMPARISON", "LEGEND"),
                "ReviewStatus", List.of("PENDING", "CONFIRMED", "HELD"),
                "Verdict", List.of("MATCH", "DIFFERENT", "CONDITION_UNMET", "NOT_COMPARABLE"),
                "ExportFormat", List.of("CSV", "PDF", "SHD"),
                "ExportState", List.of("QUEUED", "RUNNING", "READY", "FAILED"),
                "LatsCheckResult", List.of("PASS", "FAIL")));
        // 이 계약이 정한 6종(SourceRefKind는 SourceRef의 판별 값으로 확인한다)
        expected.putAll(Map.of(
                "PipingMode", List.of("NEW_ROUTE", "REUSE_ROUTE", "REUSE_PIPE", "REPLACE_AFTER_DEMO"),
                "DrawingUnit", List.of("MM", "M"),
                "LengthKind", List.of("PLANAR", "DWG_RECORDED", "DESIGN_ACTUAL", "EQUIVALENT", "FIELD_INPUT"),
                "ElementKind", List.of("PIPE_SEGMENT", "OUTDOOR_UNIT", "INDOOR_UNIT", "BRANCH_FITTING", "RISER"),
                "CheckStepResult", List.of("PASS", "FAIL", "SKIPPED")));

        expected.forEach((name, values) -> assertThat(strings(schemas.path(name).path("enum"))).as(name).isEqualTo(values));
        assertThat(mappingKeys("SourceRef")).isEqualTo(Set.of("CAD", "PDF", "XLSX", "HWP", "AI", "MANUAL"));
        assertThat(mappingKeys("ReviewValue")).isEqualTo(Set.of("SEGMENT_LENGTH", "SEGMENT_HEIGHT", "SEGMENT_DIAMETER",
                "EQUIPMENT", "DRAWING_UNIT", "LEGEND", "COMPARISON"));
        assertThat(mappingKeys("ReviewChange")).isEqualTo(Set.of("EDIT", "CONFIRM", "HOLD"));
        assertThat(mappingKeys("CreateExportRequest")).isEqualTo(Set.of("SHD", "CSV", "PDF"));
    }

    @Test
    void discriminatorIsOnEverySubtype() {
        for (String parent : List.of("SourceRef", "ReviewValue", "ReviewChange", "CreateExportRequest")) {
            String property = schemas.path(parent).path("discriminator").path("propertyName").asString();
            schemas.path(parent).path("discriminator").path("mapping").properties().forEach(m -> {
                JsonNode sub = resolve(m.getValue().asString());
                assertThat(strings(sub.path("properties").path(property).path("enum"))).containsExactly(m.getKey());
                assertThat(strings(sub.path("required"))).contains(property);
            });
        }
    }

    @Test
    void requestRequiredFieldsAndConstraints() {
        Map<String, Set<String>> required = Map.ofEntries(
                Map.entry("CreateProjectRequest", Set.of("name")),
                Map.entry("CreateUploadRequest", Set.of("fileName", "contentType", "fileSize", "role")),
                Map.entry("CreateDocumentRequest", Set.of("objectKey", "fileName", "role", "requestId")),
                Map.entry("CreateAnalysisRequest", Set.of("drawingId", "requestId")),
                Map.entry("SaveReviewsRequest", Set.of("reviewVersion", "items")),
                Map.entry("EditReviewChange", Set.of("itemId", "action", "value", "reason")),
                Map.entry("ConfirmReviewChange", Set.of("itemId", "action", "reason")),
                Map.entry("HoldReviewChange", Set.of("itemId", "action", "reason")),
                Map.entry("ManualEvidence", Set.of("note")),
                Map.entry("ShdExportRequest", Set.of("systemKey", "reviewVersion", "format", "targetVersion", "requestId")),
                Map.entry("CsvExportRequest", Set.of("systemKey", "reviewVersion", "format", "requestId")),
                Map.entry("PdfExportRequest", Set.of("systemKey", "reviewVersion", "format", "requestId")),
                Map.entry("LatsChecksInput", Set.of("shdImport", "valueMatch", "hvcReopen", "systemCheck")),
                Map.entry("CreateLatsCheckRequest", Set.of("appVersion", "sha256", "result", "checks")),
                Map.entry("CheckStep", Set.of("result")));
        required.forEach((name, fields) -> assertThat(new HashSet<>(strings(schemas.path(name).path("required")))).as(name).isEqualTo(fields));
        assertThat(schemas.path("Scope").has("required")).isFalse();

        assertThat(number(prop("CreateProjectRequest", "name"), "minLength")).isEqualTo(1);
        assertThat(number(prop("CreateProjectRequest", "name"), "maxLength")).isEqualTo(200);
        assertThat(number(prop("CreateUploadRequest", "fileSize"), "minimum")).isEqualTo(1);
        assertThat(number(prop("CreateUploadRequest", "fileSize"), "maximum")).isEqualTo(52_428_800);
        assertThat(prop("CreateUploadRequest", "fileSize").path("type").asString()).isEqualTo("integer");
        assertThat(number(prop("CreateAnalysisRequest", "floorCount"), "minimum")).isEqualTo(1);
        for (String field : List.of("scale", "floorHeightM")) {
            assertThat(number(prop("CreateAnalysisRequest", field), "minimum")).isZero();
            assertThat(prop("CreateAnalysisRequest", field).path("exclusiveMinimum").asBoolean()).isTrue();
        }
        assertThat(number(prop("SaveReviewsRequest", "items"), "minItems")).isEqualTo(1);
        assertThat(number(prop("SaveReviewsRequest", "reviewVersion"), "minimum")).isZero();
        assertThat(number(prop("AnalysisView", "maxAttempts"), "minimum")).isEqualTo(3);
        assertThat(number(prop("AnalysisView", "maxAttempts"), "maximum")).isEqualTo(3);
        assertThat(prop("HoldReviewChange", "value").isMissingNode()).as("HOLD 계약에는 value가 없다").isTrue();
        assertThat(schemas.path("HoldReviewChange").path("additionalProperties").asBoolean(true)).as("HOLD는 다른 속성을 받지 않는다").isFalse();
        assertThat(doc.toString()).as("상한 없는 maxItems").doesNotContain("\"maxItems\":2147483647");
        for (String schema : List.of("PreviewElement", "Polyline")) {
            JsonNode point = prop(schema, "points").path("items");
            assertThat(number(point, "minItems")).as(schema).isEqualTo(2);
            assertThat(number(point, "maxItems")).as(schema).isEqualTo(2);
        }
        assertThat(number(prop("Polyline", "points"), "minItems")).isEqualTo(2);
        assertThat(number(prop("PreviewElement", "points"), "minItems")).isEqualTo(1);
        assertThat(prop("CreateLatsCheckRequest", "sha256").path("pattern").asString()).isEqualTo("^[0-9a-fA-F]{64}$");
    }

    @Test
    void responseRequiredAndNullable() {
        assertShape("AnalysisView",
                Set.of("analysisId", "projectId", "state", "attemptNo", "maxAttempts", "reviewVersion", "compareVersion", "input",
                        "layers", "systems", "reviewItems"),
                Set.of("stage", "errorCode", "suggestedInputs", "nextCursor", "preview"));
        assertShape("ReviewItem",
                Set.of("itemId", "targetKey", "kind", "status", "original", "shdRequired", "sourceRefs"),
                Set.of("systemKey", "elementId", "verdict", "adopted", "holdCode", "holdReason", "lastRevision", "typeText", "requirements", "modelCandidates"));
        assertShape("EquipmentRequirements", Set.of("ambiguous"),
                Set.of("heatingKw", "powerSupply", "refrigerant", "documentModel", "documentNotes", "modelConflict"));
        assertShape("ModelCandidate", Set.of("model", "reason"), Set.of("name", "coolingKw", "aiType", "aiAgreed"));
        assertShape("ExportView",
                Set.of("exportId", "analysisId", "format", "state", "systemKey", "reviewVersion", "createdAt", "latsChecks", "draft", "current"),
                Set.of("targetVersion", "fileName", "sha256", "downloadUrl", "downloadExpiresAt", "downloadedAt", "errorCode"));
        assertShape("ProjectDetail",
                Set.of("projectId", "name", "aiEnabled", "createdAt", "documents", "analyses"),
                Set.of("externalRef"));
        assertShape("ProjectSummary", Set.of("projectId", "name", "createdAt"),
                Set.of("externalRef", "latestAnalysis", "latestDrawing", "shdProgress"));
        assertShape("ShdProgress", Set.of("targetSystems", "readySystems", "downloadedSystems", "draftDownloadedSystems",
                "unconnectedSystems", "excludedFragments"), Set.of());
        assertShape("LatestDrawing", Set.of("documentId", "fileName", "fileSize"), Set.of("revisionLabel"));
        assertThat(prop("ProjectSummary", "latestDrawing").path("oneOf").get(0).path("$ref").asString())
                .isEqualTo("#/components/schemas/LatestDrawing");
        assertShape("AnalysisInput",
                Set.of("drawingId", "documentIds", "scope", "pipingMode"),
                Set.of("unit", "scale", "floorCount", "floorHeightM", "branchHeightM", "indoorHeightM", "floorHeights", "layerRoles", "topologyHints", "comparisonSystemKeys"));
        assertShape("TopologyView",
                Set.of("bounds", "unmatchedLinkHints", "unmatchedUnitHints", "fragments", "floorRegions", "pipeNotes"),
                Set.of());
        assertShape("TopologyPipeNote",
                Set.of("id", "handle", "text", "point", "layer", "kind", "medium", "status", "globalCondition", "source"),
                Set.of("floor", "sheet", "terminal", "systemKey", "reason", "leaderHandle", "holdCode"));
        assertShape("TopologyFragment",
                Set.of("systemKey", "indoorUnitCount", "pipes", "terminals", "units", "suggestions",
                        "automaticLinks", "excludedAutomaticLinks", "systemNames", "rooms", "connectionReasons"),
                Set.of("holdReason", "appliedLinks"));
        assertShape("TopologyLinkHint", Set.of("from", "to", "floors"), Set.of("candidate", "fromLabel", "toLabel"));
        assertShape("TopologySuggestion", Set.of("from", "to", "floors", "candidate", "reason", "strong", "evidence", "evidenceLabels", "evidenceHandles"),
                Set.of("choiceGroup", "fromLabel", "toLabel"));
        assertShape("Layer", Set.of("name", "entityCounts", "textSamples"), Set.of("role", "aiCandidate"));
        assertShape("LayerAiCandidate", Set.of("role", "evidenceSamples"), Set.of("status", "reason", "holdCode", "disagreedRoles"));
        assertShape("ManualSourceRef", Set.of("kind", "sourceRefId", "documentId", "note"), Set.of("documentId", "measuredAt"));
        assertThat(isNullOnly(prop("ManualSourceRef", "documentId"))).isTrue();
        // S1 실패 코드마다 담당자가 할 일이 계약에 있다(DXF 안내, PR 11)
        assertThat(prop("AnalysisView", "errorCode").path("description").asString()).contains(
                "DWG_CONVERSION_FAILED(", "DXF_READ_FAILED(", "UNSUPPORTED_DRAWING(", "SOURCE_CHANGED(", "WORKER_ERROR(");
        assertThat(prop("Problem", "code").path("description").asString()).contains("UNSUPPORTED_CONTENT_TYPE")
                .doesNotContain("NOT_IMPLEMENTED");
        assertShape("SystemSummary",
                Set.of("systemKey", "indoorUnitCount", "segmentCount", "lengthSummaries", "pendingCount", "heldCount",
                        "shdRequiredUnconfirmedCount", "floorNames"),
                Set.of("outdoorUnitTag", "maxActualLengthM", "comparisonKey"));
        assertShape("ExportSummary",
                Set.of("exportId", "format", "state", "systemKey", "reviewVersion", "createdAt", "draft", "current"),
                Set.of("targetVersion", "sha256", "errorCode", "latestLatsCheckResult", "downloadedAt"));
        assertShape("LatsCheckView",
                Set.of("latsCheckId", "checkedBy", "appVersion", "result", "sha256", "checks", "checkedAt"),
                Set.of("evidenceKey"));
        assertShape("LatsChecks", Set.of("extra"), Set.of("shdImport", "valueMatch", "hvcReopen", "systemCheck"));
        assertShape("CheckStep", Set.of("result"), Set.of("note"));
        assertShape("PreviewElement", Set.of("elementId", "elementKind", "points"),
                Set.of("tag", "fromNodeId", "toNodeId", "riserElbowsEstimated", "estimated", "floorPath", "floorTransitions", "riserFloors"));
        assertShape("Preview", Set.of("systemKey", "bounds", "elements", "hasBackground", "floorRegions"), Set.of());
        assertShape("FloorRegion", Set.of("id", "floor", "label", "purpose", "outline"),
                Set.of("level", "indoorCount", "outdoorCount"));
        assertShape("FloorStep", Set.of("point"), Set.of("floorId", "floor"));
        assertShape("Problem",
                Set.of("type", "title", "status", "detail", "instance", "code"),
                Set.of("errors", "currentReviewVersion", "currentState", "allowedExtensions", "items", "expectedVersion"));
    }

    @Test
    void everyLeafHasExample() {
        List<String> missing = new ArrayList<>();
        schemas.properties().forEach(s -> checkExamples(s.getValue(), s.getKey(), missing, new HashSet<>()));
        doc.path("paths").forEach(path -> path.forEach(op -> op.path("parameters").forEach(p -> {
            if (!p.has("example")) {
                missing.add("parameter " + p.path("name").asString());
            }
        })));
        assertThat(missing).isEmpty();
    }

    /** nullable 참조 필드는 oneOf(참조, null 전용)다. allOf로 감싸면 생성 타입이 판별 필드를 잃는다. 3.0 검증기는 null을 거부한다. */
    @Test
    void nullableReferencesAreOneOfWithNull() {
        List<String> wrong = new ArrayList<>();
        schemas.properties().forEach(s -> s.getValue().path("properties").properties().forEach(p -> {
            JsonNode v = p.getValue();
            if (v.has("allOf")) {
                wrong.add(s.getKey() + "." + p.getKey() + " allOf");
            }
            if (v.has("oneOf")) {
                JsonNode one = v.path("oneOf");
                if (one.size() != 2 || !one.get(0).has("$ref") || !isNullOnly(one.get(1))
                        || !one.get(1).path("nullable").asBoolean(false) || !one.get(1).has("type")) {
                    wrong.add(s.getKey() + "." + p.getKey());
                }
                // type 없는 nullable은 3.0 검증기가 스키마 오류로 본다
                if (v.has("nullable")) {
                    wrong.add(s.getKey() + "." + p.getKey() + " 바깥 nullable");
                }
            }
        }));
        assertThat(wrong).isEmpty();
        assertThat(prop("AnalysisView", "preview").path("oneOf").get(0).path("$ref").asString())
                .isEqualTo("#/components/schemas/Preview");
        assertThat(prop("ReviewItem", "adopted").path("oneOf").get(0).path("$ref").asString())
                .isEqualTo("#/components/schemas/ReviewValue");
    }

    /** 필드의 nullable, 예시가 참조 대상 스키마에 번지면 그 스키마를 쓰는 모든 곳의 타입이 바뀐다. */
    @Test
    void sharedSchemasAreNotPollutedByFieldAnnotations() {
        List<String> polluted = new ArrayList<>();
        schemas.properties().forEach(s -> {
            if (s.getValue().has("nullable")) {
                polluted.add(s.getKey() + " nullable");
            }
            if (s.getValue().has("properties") && s.getValue().has("example")) {
                polluted.add(s.getKey() + " example");
            }
        });
        assertThat(polluted).isEmpty();
    }

    @Test
    void noSecurityAndNoOutOfScopeApis() {
        assertThat(doc.path("components").has("securitySchemes")).isFalse();
        assertThat(doc.has("security")).isFalse();
        doc.path("paths").properties().forEach(path -> {
            assertThat(path.getKey()).doesNotContain("/api/events").doesNotContain("lats-checks/uploads");
            assertThat(path.getKey().equals("/api/exports")).isFalse();
            path.getValue().forEach(op -> {
                assertThat(op.has("security")).isFalse();
                assertThat(op.path("responses").has("501")).isFalse();
            });
        });
    }

    private void assertShape(String name, Set<String> required, Set<String> nullable) {
        JsonNode schema = schemas.path(name);
        assertThat(new HashSet<>(strings(schema.path("required")))).as(name + " required").isEqualTo(required);
        Set<String> actualNullable = new HashSet<>();
        schema.path("properties").properties().forEach(p -> {
            if (isNullable(p.getValue())) {
                actualNullable.add(p.getKey());
            }
        });
        assertThat(actualNullable).as(name + " nullable").isEqualTo(nullable);
    }

    /**
     * $ref, allOf, oneOf, anyOf, 속성, 배열 원소, 맵 값을 끝까지 따라가 말단마다 예시가 있는지 본다.
     * 예시가 그 자리의 타입(배열 원소 포함)과 맞는지도 본다. 부모에 예시가 있어도 원소를 건너뛰지 않는다.
     */
    private void checkExamples(JsonNode schema, String where, List<String> missing, Set<String> seen) {
        if (schema.has("$ref")) {
            String ref = schema.path("$ref").asString();
            if (seen.add(ref)) {
                checkExamples(resolve(ref), ref, missing, seen);
            }
            return;
        }
        if (isNullOnly(schema)) {
            return;
        }
        if (schema.has("example") && !exampleFits(schema, schema.path("example"))) {
            missing.add(where + " (예시가 타입과 다름)");
        }
        boolean composite = false;
        for (String key : List.of("allOf", "oneOf", "anyOf")) {
            if (schema.has(key)) {
                composite = true;
                schema.path(key).forEach(s -> checkExamples(s, where, missing, seen));
            }
        }
        boolean container = false;
        if (schema.has("properties")) {
            container = true;
            schema.path("properties").properties().forEach(p -> checkExamples(p.getValue(), where + "." + p.getKey(), missing, seen));
        }
        if (schema.has("items")) {
            container = true;
            checkExamples(schema.path("items"), where + "[]", missing, seen);
        }
        if (schema.path("additionalProperties").isObject()) {
            container = true;
            checkExamples(schema.path("additionalProperties"), where + "{}", missing, seen);
        }
        if (!composite && !container && !schema.has("example")) {
            missing.add(where);
        }
    }

    /** 예시의 JSON 종류가 스키마 type과 맞는지 본다. 배열이면 원소마다 items와 맞는지 본다. */
    private boolean exampleFits(JsonNode schema, JsonNode example) {
        if (schema.has("$ref")) {
            return exampleFits(resolve(schema.path("$ref").asString()), example);
        }
        if (example.isNull()) {
            return schema.path("nullable").asBoolean(false);
        }
        return switch (schema.path("type").asString()) {
            case "array" -> example.isArray() && (!schema.has("items")
                    || example.valueStream().allMatch(e -> exampleFits(schema.path("items"), e)));
            case "object" -> example.isObject();
            case "string" -> example.isString();
            case "integer" -> example.isIntegralNumber();
            case "number" -> example.isNumber();
            case "boolean" -> example.isBoolean();
            default -> true;
        };
    }

    /** 속성 자체가 nullable이거나 oneOf에 null 전용 분기가 있으면 null을 받는다. */
    private static boolean isNullable(JsonNode schema) {
        if (schema.path("nullable").asBoolean(false)) {
            return true;
        }
        return schema.path("oneOf").valueStream().anyMatch(OpenApiContractTest::isNullOnly);
    }

    private static boolean isNullOnly(JsonNode schema) {
        return schema.path("enum").size() == 1 && schema.path("enum").get(0).isNull();
    }

    /** 키가 없으면 asInt()가 0을 돌려 "최솟값 0"과 구분되지 않는다. 그래서 키가 있는지부터 본다. */
    private static int number(JsonNode schema, String key) {
        assertThat(schema.has(key)).as(key + " 없음").isTrue();
        return schema.path(key).asInt();
    }

    private JsonNode prop(String schema, String property) {
        return schemas.path(schema).path("properties").path(property);
    }

    private JsonNode resolve(String ref) {
        return schemas.path(ref.substring(ref.lastIndexOf('/') + 1));
    }

    private Set<String> mappingKeys(String schema) {
        Set<String> keys = new HashSet<>();
        schemas.path(schema).path("discriminator").path("mapping").propertyNames().forEach(keys::add);
        return keys;
    }

    private static List<String> strings(JsonNode array) {
        List<String> values = new ArrayList<>();
        array.forEach(v -> values.add(v.asString()));
        return values;
    }
}
