package com.latser;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.context.annotation.Import;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.ResultActions;

import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;

/** A03 같은 requestId의 재전송 판정: 요청 해시가 같으면 그 분석, 다르면 409 (DB 설계 4장 작업 재요청, 개발 계획 5.8의 2번) */
@SpringBootTest
@AutoConfigureMockMvc
@Import(TestcontainersConfiguration.class)
class AnalysisRequestTest {

    static final JsonMapper JSON = JsonMapper.builder().build();

    @Autowired
    MockMvc mvc;

    @Autowired
    JdbcTemplate jdbc;

    String analyses;
    UUID drawing;
    UUID spec;

    @BeforeEach
    void projectWithDocuments() throws Exception {
        UUID projectId = UUID.fromString(body(postJson("/api/projects", "{\"name\": \"분석 재전송 시험\"}"))
                .get("projectId").asString());
        analyses = "/api/projects/" + projectId + "/analyses";
        drawing = document(projectId, "DRAWING", "dwg");
        spec = document(projectId, "SPEC", "pdf");
    }

    @Test
    void sameBodyIsSameAnalysisAndOtherBodyIs409() throws Exception {
        String requestId = UUID.randomUUID().toString();
        String first = "{\"drawingId\": \"%s\", \"requestId\": \"%s\"}".formatted(drawing, requestId);
        String analysisId = accepted(postJson(analyses, first));
        assertThat(accepted(postJson(analyses, first))).isEqualTo(analysisId);

        conflict(postJson(analyses, "{\"drawingId\": \"%s\", \"documentIds\": [\"%s\"], \"requestId\": \"%s\"}"
                .formatted(drawing, spec, requestId)));
        // 재전송 판정이 도면 확인보다 먼저다
        conflict(postJson(analyses, "{\"drawingId\": \"%s\", \"requestId\": \"%s\"}".formatted(UUID.randomUUID(), requestId)));
        assertThat(rows(requestId)).isEqualTo(1);
    }

    @Test
    void keysWithoutValueAreLeftOutOfTheHash() throws Exception {
        String requestId = UUID.randomUUID().toString();
        String analysisId = accepted(postJson(analyses, "{\"drawingId\": \"%s\", \"requestId\": \"%s\"}".formatted(drawing, requestId)));
        for (String extra : List.of("\"scope\": null", "\"scope\": {}", "\"scope\": {\"building\": null, \"floors\": null}",
                "\"documentIds\": []", "\"layerRoles\": {}", "\"unit\": null, \"scale\": null, \"floorCount\": null")) {
            String body = "{\"drawingId\": \"%s\", %s, \"requestId\": \"%s\"}".formatted(drawing, extra, requestId);
            assertThat(accepted(postJson(analyses, body))).as(extra).isEqualTo(analysisId);
        }
        // 기본값을 채워 비교하지 않는다. 생략과 NEW_ROUTE는 다른 요청이다
        conflict(postJson(analyses, "{\"drawingId\": \"%s\", \"pipingMode\": \"NEW_ROUTE\", \"requestId\": \"%s\"}"
                .formatted(drawing, requestId)));
        // 빈 문자열은 값이다
        conflict(postJson(analyses, "{\"drawingId\": \"%s\", \"scope\": {\"building\": \"\"}, \"requestId\": \"%s\"}"
                .formatted(drawing, requestId)));
    }

    @Test
    void topologyHintsEmptyFormsAreIdempotentAndOrderChangeIs409() throws Exception {
        String requestId = UUID.randomUUID().toString();
        String roles = "\"layerRoles\": {\"PIPE\": \"REFRIGERANT_PIPE\"}";
        String analysisId = accepted(postJson(analyses,
                "{\"drawingId\": \"%s\", %s, \"requestId\": \"%s\"}".formatted(drawing, roles, requestId)));
        for (String extra : List.of(
                "\"topologyHints\": null",
                "\"topologyHints\": {}",
                "\"topologyHints\": {\"links\": [], \"units\": []}",
                "\"topologyHints\": {\"links\": null, \"units\": null}",
                "\"topologyHints\": {\"links\": []}")) {
            String body = "{\"drawingId\": \"%s\", %s, %s, \"requestId\": \"%s\"}".formatted(drawing, roles, extra, requestId);
            assertThat(accepted(postJson(analyses, body))).as(extra).isEqualTo(analysisId);
        }

        // 비어 있지 않은 배열은 순서를 유지하므로 순서만 바꾼 재전송은 409다
        String orderedReq = UUID.randomUUID().toString();
        String first = """
                {"drawingId": "%s", %s,
                 "topologyHints": {"units": [{"x": 100.0, "y": 200.0, "kind": "OUTDOOR"}, {"x": 300.0, "y": 400.0, "kind": "INDOOR"}]},
                 "requestId": "%s"}""".formatted(drawing, roles, orderedReq);
        String second = """
                {"drawingId": "%s", %s,
                 "topologyHints": {"units": [{"x": 300.0, "y": 400.0, "kind": "INDOOR"}, {"x": 100.0, "y": 200.0, "kind": "OUTDOOR"}]},
                 "requestId": "%s"}""".formatted(drawing, roles, orderedReq);
        accepted(postJson(analyses, first));
        conflict(postJson(analyses, second));
    }

    @Test
    void nonEmptyTopologyHintsWithoutLayerRolesIs400BeforeIdempotencyLookup() throws Exception {
        String requestId = UUID.randomUUID().toString();
        accepted(postJson(analyses, "{\"drawingId\": \"%s\", \"requestId\": \"%s\"}".formatted(drawing, requestId)));
        // 기존 requestId로 재전송해도 layerRoles 없는 비어 있지 않은 힌트는 409가 아니라 400이다
        String invalid = """
                {"drawingId": "%s",
                 "topologyHints": {"units": [{"x": 100.0, "y": 200.0, "kind": "OUTDOOR"}]},
                 "requestId": "%s"}""".formatted(drawing, requestId);
        postJson(analyses, invalid)
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.code").value("VALIDATION_FAILED"))
                .andExpect(jsonPath("$.errors[0].field").value("topologyHints"));
        // 신규 requestId도 400
        String freshInvalid = """
                {"drawingId": "%s",
                 "topologyHints": {"links": [{"from": [0.0, 0.0], "to": [1000.0, 0.0], "floors": 1}]},
                 "requestId": "%s"}""".formatted(drawing, UUID.randomUUID());
        postJson(analyses, freshInvalid)
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.code").value("VALIDATION_FAILED"))
                .andExpect(jsonPath("$.errors[0].field").value("topologyHints"));
    }

    @Test
    void keyOrderDoesNotChangeTheHash() throws Exception {
        String requestId = UUID.randomUUID().toString();
        String analysisId = accepted(postJson(analyses, """
                {"drawingId": "%s", "layerRoles": {"DVM_PIPE": "REFRIGERANT_PIPE", "공조배관": "DRAIN_PIPE"},
                 "scope": {"building": "본관", "floors": ["2F", "3F"]}, "requestId": "%s"}""".formatted(drawing, requestId)));
        assertThat(accepted(postJson(analyses, """
                {"requestId": "%s", "scope": {"floors": ["2F", "3F"], "building": "본관"},
                 "layerRoles": {"공조배관": "DRAIN_PIPE", "DVM_PIPE": "REFRIGERANT_PIPE"}, "drawingId": "%s"}"""
                .formatted(requestId, drawing)))).isEqualTo(analysisId);
    }

    /** INSERT가 밀린 쪽도 해시를 다시 비교한다. 같은 본문이면 둘 다 같은 분석이고 다른 본문이면 하나는 409다 */
    @Test
    void concurrentRequestsWithSameRequestId() throws Exception {
        ExecutorService pool = Executors.newFixedThreadPool(2);
        try {
            for (int round = 0; round < 20; round++) {
                for (boolean sameBody : new boolean[] {true, false}) {
                    String requestId = UUID.randomUUID().toString();
                    String a = "{\"drawingId\": \"%s\", \"requestId\": \"%s\"}".formatted(drawing, requestId);
                    String b = sameBody ? a : "{\"drawingId\": \"%s\", \"documentIds\": [\"%s\"], \"requestId\": \"%s\"}"
                            .formatted(drawing, spec, requestId);
                    CountDownLatch start = new CountDownLatch(1);
                    List<Future<ResultActions>> calls = new ArrayList<>();
                    for (String body : List.of(a, b)) {
                        calls.add(pool.submit(() -> {
                            start.await();
                            return postJson(analyses, body);
                        }));
                    }
                    start.countDown();
                    List<Integer> statuses = new ArrayList<>();
                    List<String> ids = new ArrayList<>();
                    for (Future<ResultActions> call : calls) {
                        var response = call.get().andReturn().getResponse();
                        statuses.add(response.getStatus());
                        if (response.getStatus() == 202) {
                            ids.add(JSON.readTree(response.getContentAsString()).get("analysisId").asString());
                        }
                    }
                    if (sameBody) {
                        assertThat(statuses).as("round %d", round).containsExactly(202, 202);
                        assertThat(ids.get(0)).isEqualTo(ids.get(1));
                    } else {
                        assertThat(statuses).as("round %d", round).containsExactlyInAnyOrder(202, 409);
                    }
                    assertThat(rows(requestId)).isEqualTo(1);
                }
            }
        } finally {
            pool.shutdownNow();
        }
    }

    private UUID document(UUID projectId, String role, String extension) {
        UUID id = UUID.randomUUID();
        jdbc.update("""
                INSERT INTO document (id, project_id, role, object_key, file_name, file_size, request_id, request_hash)
                VALUES (?, ?, ?, ?, ?, 10, ?, 'seed')""",
                id, projectId, role, "projects/%s/uploads/%s.%s".formatted(projectId, id, extension), "a." + extension,
                UUID.randomUUID());
        return id;
    }

    private int rows(String requestId) {
        return jdbc.queryForObject("SELECT count(*) FROM analysis WHERE request_id = ?::uuid", Integer.class, requestId);
    }

    private static String accepted(ResultActions result) throws Exception {
        return body(result.andExpect(status().isAccepted())).get("analysisId").asString();
    }

    private static void conflict(ResultActions result) throws Exception {
        result.andExpect(status().isConflict()).andExpect(jsonPath("$.code").value("IDEMPOTENCY_CONFLICT"));
    }

    private ResultActions postJson(String url, String json) throws Exception {
        return mvc.perform(post(url).contentType(MediaType.APPLICATION_JSON).content(json));
    }

    private static JsonNode body(ResultActions result) throws Exception {
        return JSON.readTree(result.andReturn().getResponse().getContentAsString());
    }
}
