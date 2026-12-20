package com.latser;

import static org.assertj.core.api.Assertions.assertThat;
import static org.hamcrest.Matchers.nullValue;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;

import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.context.annotation.Import;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.mock.web.MockHttpServletResponse;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.ResultActions;

import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;

/**
 * MS 골격 경로(개발 계획 v1.0 7장)의 API 부분. 워커가 할 일(REVIEW 전환, 레이어와 계통 저장)은 SQL로 대신한다. 출력은 ExportTest가 본다.
 */
@SpringBootTest
@AutoConfigureMockMvc
@Import(TestcontainersConfiguration.class)
class SkeletonPathTest {

    static final JsonMapper JSON = JsonMapper.builder().build();
    // worker/export/skeleton.py의 고정 계통과 같은 모양: 분기관 2개, 실내기 3대, 구간 5개
    static final String FIXED_GRAPH = """
            {"system_name": "Multi V 1", "outdoor": {"model": "RPUW082X9V"},
             "root": {"type": "BRANCH", "pipe": {"real_m": 13.7, "elbows": 3}, "children": [
               {"type": "INDOOR", "model": "RNW100PA2S", "pipe": {"real_m": 6.7, "elbows": 2}},
               {"type": "BRANCH", "pipe": {"real_m": 4.0, "elbows": 1}, "children": [
                 {"type": "INDOOR", "model": "RNW072PA2S", "pipe": {"real_m": 3.5, "elbows": 0}},
                 {"type": "INDOOR", "model": "RNW072PA2S", "pipe": {"real_m": 2.25, "elbows": 4}}]}]}}""";

    @Autowired
    MockMvc mvc;

    @Autowired
    JdbcTemplate jdbc;

    @Value("${s3.public-endpoint}")
    String s3Endpoint;

    @Test
    void walksSkeletonPathFromProjectToFirstReview() throws Exception {
        String projectId = body(postJson("/api/projects", "{\"name\": \"골격 시험\"}").andExpect(status().isCreated()))
                .get("projectId").asString();

        String project = "/api/projects/" + projectId;
        JsonNode ticket = body(postJson(project + "/uploads",
                "{\"fileName\": \"붙임3_2 도면냉난방설비.DWG\", \"contentType\": \"application/octet-stream\", \"fileSize\": 52428, \"role\": \"DRAWING\"}")
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.method").value("PUT"))
                .andExpect(jsonPath("$.headers.Content-Type").value("application/octet-stream")));
        String objectKey = ticket.get("objectKey").asString();
        // 원본 이름(한글, 공백, 대문자 확장자)은 키에 들어가지 않는다
        assertThat(objectKey).matches("projects/" + projectId + "/uploads/[0-9a-f-]{36}\\.dwg");
        assertThat(ticket.get("uploadUrl").asString())
                .startsWith(s3Endpoint + "/latser-test/" + objectKey + "?")
                .contains("X-Amz-Signature=");
        SignedPut.put(ticket, 52428);

        String docRequest = """
                {"objectKey": "%s", "fileName": "붙임3_2 도면냉난방설비.DWG", "role": "DRAWING", "requestId": "%s"}"""
                .formatted(objectKey, UUID.randomUUID());
        String documentId = body(postJson(project + "/documents", docRequest).andExpect(status().isCreated()))
                .get("documentId").asString();
        postJson(project + "/documents", docRequest).andExpect(status().isCreated())
                .andExpect(jsonPath("$.documentId").value(documentId));

        String analysisRequest = "{\"drawingId\": \"%s\", \"requestId\": \"%s\"}".formatted(documentId, UUID.randomUUID());
        String analysisId = body(postJson(project + "/analyses", analysisRequest)
                .andExpect(status().isAccepted())
                .andExpect(jsonPath("$.state").value("QUEUED"))).get("analysisId").asString();
        postJson(project + "/analyses", analysisRequest).andExpect(status().isAccepted())
                .andExpect(jsonPath("$.analysisId").value(analysisId));

        // 워커 대신: 첫 분석을 끝내고 레이어와 고정 계통을 남긴다
        UUID aid = UUID.fromString(analysisId);
        jdbc.update("UPDATE analysis SET state = 'REVIEW', stage = 'LAYER_ROLES', attempt_no = 1 WHERE id = ?", aid);
        jdbc.update("""
                INSERT INTO drawing_layer (analysis_id, layer_name, entity_counts, text_samples)
                VALUES (?, 'DVM_PIPE', '{"LWPOLYLINE": 125, "TEXT": 3}', '["RNW0721C2S"]')""", aid);
        jdbc.update("INSERT INTO system_graph (id, analysis_id, system_key, graph_json) VALUES (?, ?, 'SKELETON-1', ?::jsonb)",
                UUID.randomUUID(), aid, FIXED_GRAPH);

        mvc.perform(get("/api/analyses/" + analysisId))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.analysisId").value(analysisId))
                .andExpect(jsonPath("$.projectId").value(projectId))
                .andExpect(jsonPath("$.state").value("REVIEW"))
                .andExpect(jsonPath("$.stage").value("LAYER_ROLES"))
                .andExpect(jsonPath("$.attemptNo").value(1))
                .andExpect(jsonPath("$.maxAttempts").value(3))
                .andExpect(jsonPath("$.reviewVersion").value(0))
                .andExpect(jsonPath("$.compareVersion").value(0))
                .andExpect(jsonPath("$.input.drawingId").value(documentId))
                .andExpect(jsonPath("$.input.documentIds").isEmpty())
                .andExpect(jsonPath("$.input.pipingMode").value("NEW_ROUTE"))
                .andExpect(jsonPath("$.input.scope").isMap())
                .andExpect(jsonPath("$.layers[0].name").value("DVM_PIPE"))
                .andExpect(jsonPath("$.layers[0].entityCounts.LWPOLYLINE").value(125))
                .andExpect(jsonPath("$.layers[0].textSamples[0]").value("RNW0721C2S"))
                .andExpect(jsonPath("$.layers[0].aiCandidate").value(nullValue()))
                .andExpect(jsonPath("$.systems[0].systemKey").value("SKELETON-1"))
                .andExpect(jsonPath("$.systems[0].indoorUnitCount").value(3))
                .andExpect(jsonPath("$.systems[0].segmentCount").value(5))
                .andExpect(jsonPath("$.systems[0].lengthSummaries").isEmpty())
                .andExpect(jsonPath("$.systems[0].pendingCount").value(0))
                .andExpect(jsonPath("$.systems[0].heldCount").value(0))
                .andExpect(jsonPath("$.systems[0].shdRequiredUnconfirmedCount").value(0))
                .andExpect(jsonPath("$.reviewItems").isEmpty())
                .andExpect(jsonPath("$.suggestedInputs").value(nullValue()));

        // 워커가 L1 후보를 남긴 레이어(D-064, D-072). 12종 밖 코드나 모양이 틀린 값은 응답을 깨지 않고 null이다
        jdbc.update("""
                UPDATE drawing_layer SET ai_candidates = '{"role": "UNIT_LABEL", "evidenceSamples": ["RNW0721C2S"],
                  "status": "SURE", "reason": "장비 모델명 글자", "holdCode": "AI_NO_EVIDENCE",
                  "model": "gpt-6-luna", "promptVersion": "l1-v3"}' WHERE analysis_id = ?""", aid);
        jdbc.update("""
                INSERT INTO drawing_layer (analysis_id, layer_name, entity_counts, text_samples, ai_candidates)
                VALUES (?, 'ZZ_H1', '{"LINE": 1}', '[]',
                        '{"role": "PIPE_TAG", "evidenceSamples": [], "status": "HELD", "reason": "관경 번호", "holdCode": "AI_OUT_OF_DOMAIN"}'),
                       (?, 'ZZ_H2', '{"LINE": 1}', '[]', '{"role": "PIPE_TAG", "evidenceSamples": [], "status": "HELD", "holdCode": "오타"}'),
                       (?, 'ZZ_H3', '{"LINE": 1}', '[]', '{"role": "PIPE_TAG", "evidenceSamples": [], "status": "HELD", "holdCode": null}'),
                       (?, 'ZZ_H4', '{"LINE": 1}', '[]', '{"role": "PIPE_TAG", "evidenceSamples": [], "status": "HELD", "holdCode": 3}'),
                       (?, 'ZZ_OTHER', '{"LINE": 1}', '[]', '{"role": "GAS_PIPE", "evidenceSamples": []}'),
                       (?, 'ZZ_P1', '{"LINE": 1}', '[]', '{"role": {}, "evidenceSamples": []}'),
                       (?, 'ZZ_P2', '{"LINE": 1}', '[]', '{"role": "UNKNOWN", "evidenceSamples": {}}'),
                       (?, 'ZZ_P3', '{"LINE": 1}', '[]', '{"role": "UNKNOWN", "evidenceSamples": [], "status": "MAYBE", "reason": 3}'),
                       (?, 'ZZ_V2', '{"LINE": 1}', '[]', '{"role": "ANNOTATION", "evidenceSamples": [], "promptVersion": "l1-v2"}'),
                       (?, 'ZZ_X1', '{"LINE": 1}', '[]', '{"role": "DRAIN_PIPE", "evidenceSamples": [], "status": "HELD",
                         "holdCode": "AI_DISAGREE", "disagreedRoles": ["DRAIN_PIPE", "REFRIGERANT_PIPE", "오타", 3]}'),
                       (?, 'ZZ_X2', '{"LINE": 1}', '[]', '{"role": "DRAIN_PIPE", "evidenceSamples": [], "status": "HELD",
                         "holdCode": "AI_NO_RESPONSE"}'),
                       (?, 'ZZ_X3', '{"LINE": 1}', '[]', '{"role": "REFRIGERANT_PIPE", "evidenceSamples": [], "status": "HELD",
                         "holdCode": "CAD_NO_INDOOR_LINK"}'),
                       (?, 'ZZ_X4', '{"LINE": 1}', '[]', '{"role": "LEGEND_TABLE", "evidenceSamples": [], "status": "HELD",
                         "holdCode": "CAD_MIXED_LAYER"}'),
                       (?, 'ZZ_X5', '{"LINE": 1}', '[]', '{"role": "REFRIGERANT_PIPE", "evidenceSamples": [], "status": "HELD",
                         "holdCode": "CAD_NO_OUTDOOR_LINK"}')""",
                aid, aid, aid, aid, aid, aid, aid, aid, aid, aid, aid, aid, aid, aid);
        mvc.perform(get("/api/analyses/" + analysisId))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.layers[0].aiCandidate.role").value("UNIT_LABEL"))
                .andExpect(jsonPath("$.layers[0].aiCandidate.evidenceSamples[0]").value("RNW0721C2S"))
                .andExpect(jsonPath("$.layers[0].aiCandidate.status").value("SURE"))
                .andExpect(jsonPath("$.layers[0].aiCandidate.reason").value("장비 모델명 글자"))
                .andExpect(jsonPath("$.layers[0].aiCandidate.holdCode").value(nullValue()))   // HELD가 아니면 보류 코드는 없다
                .andExpect(jsonPath("$.layers[0].aiCandidate.model").doesNotExist())
                .andExpect(jsonPath("$.layers[0].role").value(nullValue()))
                // HELD 후보는 역할 칸을 미리 채우지 않도록 역할을 UNKNOWN으로 내고 이유와 보류 코드를 준다
                .andExpect(jsonPath("$.layers[1].name").value("ZZ_H1"))
                .andExpect(jsonPath("$.layers[1].aiCandidate.role").value("UNKNOWN"))
                .andExpect(jsonPath("$.layers[1].aiCandidate.status").value("HELD"))
                .andExpect(jsonPath("$.layers[1].aiCandidate.reason").value("관경 번호"))
                .andExpect(jsonPath("$.layers[1].aiCandidate.holdCode").value("AI_OUT_OF_DOMAIN"))
                .andExpect(jsonPath("$.layers[2].name").value("ZZ_H2"))
                .andExpect(jsonPath("$.layers[2].aiCandidate.role").value("UNKNOWN"))
                .andExpect(jsonPath("$.layers[2].aiCandidate.holdCode").value(nullValue()))   // 모르는 보류 코드
                // HELD인데 보류 코드가 null이거나 문자열이 아니어도 조회를 깨지 않고 그 필드만 null이다
                .andExpect(jsonPath("$.layers[3].name").value("ZZ_H3"))
                .andExpect(jsonPath("$.layers[3].aiCandidate.status").value("HELD"))
                .andExpect(jsonPath("$.layers[3].aiCandidate.holdCode").value(nullValue()))
                .andExpect(jsonPath("$.layers[4].name").value("ZZ_H4"))
                .andExpect(jsonPath("$.layers[4].aiCandidate.role").value("UNKNOWN"))
                .andExpect(jsonPath("$.layers[4].aiCandidate.holdCode").value(nullValue()))
                .andExpect(jsonPath("$.layers[5].name").value("ZZ_OTHER"))
                .andExpect(jsonPath("$.layers[5].aiCandidate").value(nullValue()))
                .andExpect(jsonPath("$.layers[6].aiCandidate").value(nullValue()))     // 모양이 틀린 저장 값도 조회를 깨지 않는다
                .andExpect(jsonPath("$.layers[7].name").value("ZZ_P2"))
                .andExpect(jsonPath("$.layers[7].aiCandidate").value(nullValue()))
                // 상태와 이유가 다른 모양이면 그 필드만 null이고 후보는 남는다
                .andExpect(jsonPath("$.layers[8].name").value("ZZ_P3"))
                .andExpect(jsonPath("$.layers[8].aiCandidate.role").value("UNKNOWN"))
                .andExpect(jsonPath("$.layers[8].aiCandidate.status").value(nullValue()))
                .andExpect(jsonPath("$.layers[8].aiCandidate.reason").value(nullValue()))
                // 이 필드가 생기기 전 분석은 상태, 이유, 보류 코드가 null이다
                .andExpect(jsonPath("$.layers[9].name").value("ZZ_V2"))
                .andExpect(jsonPath("$.layers[9].aiCandidate.role").value("ANNOTATION"))
                .andExpect(jsonPath("$.layers[9].aiCandidate.status").value(nullValue()))
                .andExpect(jsonPath("$.layers[9].aiCandidate.reason").value(nullValue()))
                .andExpect(jsonPath("$.layers[9].aiCandidate.holdCode").value(nullValue()))
                .andExpect(jsonPath("$.layers[9].aiCandidate.disagreedRoles").value(nullValue()))
                // 두 모델의 답이 다르면 역할은 UNKNOWN이고 두 역할을 함께 준다. 12종 밖 값은 뺀다
                .andExpect(jsonPath("$.layers[10].name").value("ZZ_X1"))
                .andExpect(jsonPath("$.layers[10].aiCandidate.role").value("UNKNOWN"))
                .andExpect(jsonPath("$.layers[10].aiCandidate.holdCode").value("AI_DISAGREE"))
                .andExpect(jsonPath("$.layers[10].aiCandidate.disagreedRoles.length()").value(2))
                .andExpect(jsonPath("$.layers[10].aiCandidate.disagreedRoles[0]").value("DRAIN_PIPE"))
                .andExpect(jsonPath("$.layers[10].aiCandidate.disagreedRoles[1]").value("REFRIGERANT_PIPE"))
                .andExpect(jsonPath("$.layers[11].aiCandidate.role").value("UNKNOWN"))
                .andExpect(jsonPath("$.layers[11].aiCandidate.holdCode").value("AI_NO_RESPONSE"))
                .andExpect(jsonPath("$.layers[11].aiCandidate.disagreedRoles").value(nullValue()))
                // 워커가 선이 실내기와 이어지지 않아 보류한 냉매 배관 후보도 역할은 UNKNOWN이고 코드는 그대로 나간다
                .andExpect(jsonPath("$.layers[12].name").value("ZZ_X3"))
                .andExpect(jsonPath("$.layers[12].aiCandidate.role").value("UNKNOWN"))
                .andExpect(jsonPath("$.layers[12].aiCandidate.holdCode").value("CAD_NO_INDOOR_LINK"))
                // 기호표 후보에 선이 많아 보류한 코드도 그대로 나간다
                .andExpect(jsonPath("$.layers[13].name").value("ZZ_X4"))
                .andExpect(jsonPath("$.layers[13].aiCandidate.role").value("UNKNOWN"))
                .andExpect(jsonPath("$.layers[13].aiCandidate.holdCode").value("CAD_MIXED_LAYER"))
                // 실외기에 닿지 않아 보류한 냉매 배관 후보도 코드가 그대로 나간다
                .andExpect(jsonPath("$.layers[14].name").value("ZZ_X5"))
                .andExpect(jsonPath("$.layers[14].aiCandidate.role").value("UNKNOWN"))
                .andExpect(jsonPath("$.layers[14].aiCandidate.holdCode").value("CAD_NO_OUTDOOR_LINK"));

        // 워커가 층 수 후보를 남긴 분석(D-060). sourceRefId와 공사 방식 제안은 아직 없다
        jdbc.update("""
                UPDATE analysis SET suggested_inputs_json = '{"floorCount": {"value": 3, "evidenceText": "1층, 2층, 3층, 지붕층"}}'
                WHERE id = ?""", aid);
        mvc.perform(get("/api/analyses/" + analysisId))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.suggestedInputs.floorCount.value").value(3))
                .andExpect(jsonPath("$.suggestedInputs.floorCount.evidenceText").value("1층, 2층, 3층, 지붕층"))
                .andExpect(jsonPath("$.suggestedInputs.floorCount.sourceRefId").value(nullValue()))
                .andExpect(jsonPath("$.suggestedInputs.pipingMode").value(nullValue()))
                .andExpect(jsonPath("$.suggestedInputs.floorHeights").value(nullValue()))
                .andExpect(jsonPath("$.suggestedInputs.layerChange").value(nullValue()));

        jdbc.update("""
                UPDATE analysis SET suggested_inputs_json = '{
                    "floorHeights":[{"level":1,"floor":"지하1층","heightM":3.5,"source":"LATS","evidenceText":"장비 높이"},
                                    {"level":2,"floor":"1층"}],
                    "branchHeight":{"heightM":3.2,"source":"LATS","evidenceText":"분기관 속성"},
                    "indoorHeight":{"heightM":2.7,"source":"DRAWING","evidenceText":"실내기 설치 높이"},
                    "ceilingNotes":[{"floor":"1층","text":"CH:2700"}]}'
                WHERE id = ?""", aid);
        mvc.perform(get("/api/analyses/" + analysisId))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.suggestedInputs.floorHeights[0].level").value(1))
                .andExpect(jsonPath("$.suggestedInputs.floorHeights[0].floor").value("지하1층"))
                .andExpect(jsonPath("$.suggestedInputs.floorHeights[0].heightM").value(3.5))
                .andExpect(jsonPath("$.suggestedInputs.floorHeights[0].source").value("LATS"))
                .andExpect(jsonPath("$.suggestedInputs.floorHeights[1].heightM").value(nullValue()))
                .andExpect(jsonPath("$.suggestedInputs.branchHeight.heightM").value(3.2))
                .andExpect(jsonPath("$.suggestedInputs.indoorHeight.source").value("DRAWING"))
                .andExpect(jsonPath("$.suggestedInputs.ceilingNotes[0].text").value("CH:2700"));

        jdbc.update("""
                UPDATE analysis SET suggested_inputs_json = '{"layerChange":{
                    "layer":"IDU","fromRole":"UNKNOWN","role":"UNIT_LABEL",
                    "beforeTrees":0,"afterTrees":2,"beforeIndoor":0,"afterIndoor":23}}'
                WHERE id = ?""", aid);
        mvc.perform(get("/api/analyses/" + analysisId))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.suggestedInputs.layerChange.layer").value("IDU"))
                .andExpect(jsonPath("$.suggestedInputs.layerChange.fromRole").value("UNKNOWN"))
                .andExpect(jsonPath("$.suggestedInputs.layerChange.role").value("UNIT_LABEL"))
                .andExpect(jsonPath("$.suggestedInputs.layerChange.afterTrees").value(2))
                .andExpect(jsonPath("$.suggestedInputs.layerChange.afterIndoor").value(23));
    }

    @Test
    void unknownProjectIsNotFound() throws Exception {
        postJson("/api/projects/" + UUID.randomUUID() + "/uploads",
                "{\"fileName\": \"a.dwg\", \"contentType\": \"application/octet-stream\", \"fileSize\": 52428, \"role\": \"DRAWING\"}")
                .andExpect(status().isNotFound())
                .andExpect(content().contentTypeCompatibleWith(MediaType.APPLICATION_PROBLEM_JSON))
                .andExpect(jsonPath("$.code").value("NOT_FOUND"));
    }

    @Test
    void unknownDrawingIsNotFound() throws Exception {
        String projectId = body(postJson("/api/projects", "{\"name\": \"도면 없음\"}")).get("projectId").asString();
        postJson("/api/projects/" + projectId + "/analyses",
                "{\"drawingId\": \"%s\", \"requestId\": \"%s\"}".formatted(UUID.randomUUID(), UUID.randomUUID()))
                .andExpect(status().isNotFound())
                .andExpect(jsonPath("$.code").value("NOT_FOUND"));
    }

    @Test
    void csvExportIsNotImplemented() throws Exception {
        String analysisId = queuedAnalysis();
        postJson("/api/analyses/" + analysisId + "/exports", """
                {"format": "CSV", "systemKey": "SKELETON-1", "reviewVersion": 0, "requestId": "%s"}"""
                .formatted(UUID.randomUUID()))
                .andExpect(status().isNotImplemented())
                .andExpect(jsonPath("$.code").value("NOT_IMPLEMENTED"));
    }

    @Test
    void unknownAnalysisAndExportAreNotFound() throws Exception {
        mvc.perform(get("/api/analyses/" + UUID.randomUUID())).andExpect(status().isNotFound());
        mvc.perform(get("/api/exports/" + UUID.randomUUID())).andExpect(status().isNotFound());
    }

    @Test
    void sameRequestIdAtOnceCreatesOneAnalysis() throws Exception {
        Uploaded up = uploaded();
        String request = "{\"drawingId\": \"%s\", \"requestId\": \"%s\"}".formatted(up.documentId(), UUID.randomUUID());
        CountDownLatch start = new CountDownLatch(1);
        ExecutorService pool = Executors.newFixedThreadPool(4);
        try {
            List<Future<MockHttpServletResponse>> calls = new ArrayList<>();
            for (int i = 0; i < 4; i++) {
                calls.add(pool.submit(() -> {
                    start.await();
                    return postJson(up.project() + "/analyses", request).andReturn().getResponse();
                }));
            }
            start.countDown();
            Set<String> ids = new HashSet<>();
            for (Future<MockHttpServletResponse> call : calls) {
                MockHttpServletResponse response = call.get();
                assertThat(response.getStatus()).isEqualTo(202);
                ids.add(JSON.readTree(response.getContentAsString()).get("analysisId").asString());
            }
            assertThat(ids).hasSize(1);
        } finally {
            pool.shutdownNow();
        }
    }

    @Test
    void unknownOptionalDocumentIsNotFound() throws Exception {
        Uploaded up = uploaded();
        postJson(up.project() + "/analyses", "{\"drawingId\": \"%s\", \"documentIds\": [\"%s\"], \"requestId\": \"%s\"}"
                .formatted(up.documentId(), UUID.randomUUID(), UUID.randomUUID()))
                .andExpect(status().isNotFound());
    }

    @Test
    void documentKeyMustBeThisProjectsUnusedUploadKey() throws Exception {
        Uploaded first = uploaded();
        Uploaded other = uploaded();
        String document = "{\"objectKey\": \"%s\", \"fileName\": \"a.dxf\", \"role\": \"DRAWING\", \"requestId\": \"%s\"}";
        postJson(first.project() + "/documents", document.formatted(other.objectKey(), UUID.randomUUID()))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.errors[0].field").value("objectKey"));
        postJson(first.project() + "/documents", document.formatted(first.objectKey(), UUID.randomUUID()))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.errors[0].field").value("objectKey"));
    }

    @Test
    void revisionLabelIsStored() throws Exception {
        String projectId = body(postJson("/api/projects", "{\"name\": \"개정\"}")).get("projectId").asString();
        String project = "/api/projects/" + projectId;
        JsonNode ticket = body(postJson(project + "/uploads",
                "{\"fileName\": \"a.dxf\", \"contentType\": \"application/dxf\", \"fileSize\": 2048, \"role\": \"DRAWING\"}"));
        SignedPut.put(ticket, 2048);
        String key = ticket.get("objectKey").asString();
        String doc = body(postJson(project + "/documents", """
                {"objectKey": "%s", "fileName": "a.dxf", "role": "DRAWING", "revisionLabel": "2026.08.28", "requestId": "%s"}"""
                .formatted(key, UUID.randomUUID()))).get("documentId").asString();
        assertThat(jdbc.queryForObject("SELECT revision_label FROM document WHERE id = ?", String.class, UUID.fromString(doc)))
                .isEqualTo("2026.08.28");
    }

    record Uploaded(String project, String objectKey, String documentId) {
    }

    /** 프로젝트 하나에 도면 하나를 등록한다. objectKey는 그 문서가 쓰고 있다 */
    private Uploaded uploaded() throws Exception {
        String projectId = body(postJson("/api/projects", "{\"name\": \"출력\"}")).get("projectId").asString();
        String project = "/api/projects/" + projectId;
        JsonNode ticket = body(postJson(project + "/uploads",
                "{\"fileName\": \"a.dxf\", \"contentType\": \"application/dxf\", \"fileSize\": 2048, \"role\": \"DRAWING\"}"));
        SignedPut.put(ticket, 2048);
        String key = ticket.get("objectKey").asString();
        String doc = body(postJson(project + "/documents", """
                {"objectKey": "%s", "fileName": "a.dxf", "role": "DRAWING", "requestId": "%s"}"""
                .formatted(key, UUID.randomUUID()))).get("documentId").asString();
        return new Uploaded(project, key, doc);
    }

    private String queuedAnalysis() throws Exception {
        Uploaded up = uploaded();
        return body(postJson(up.project() + "/analyses",
                "{\"drawingId\": \"%s\", \"requestId\": \"%s\"}".formatted(up.documentId(), UUID.randomUUID())))
                .get("analysisId").asString();
    }

    private ResultActions postJson(String url, String json) throws Exception {
        return mvc.perform(post(url).contentType(MediaType.APPLICATION_JSON).content(json));
    }

    private static JsonNode body(ResultActions result) throws Exception {
        return JSON.readTree(result.andReturn().getResponse().getContentAsString());
    }
}
