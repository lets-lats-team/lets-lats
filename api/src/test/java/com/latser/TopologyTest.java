package com.latser;

import com.latser.auth.LoginUser;
import com.latser.auth.Role;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.context.annotation.Import;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.test.web.servlet.MockMvc;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;

import java.util.List;
import java.util.UUID;
import java.util.stream.Collectors;
import java.util.stream.IntStream;

import static org.assertj.core.api.Assertions.assertThat;
import static org.hamcrest.Matchers.hasSize;
import static org.hamcrest.Matchers.nullValue;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.anonymous;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.authentication;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/** 배관 잇기 조회(GET /api/analyses/{id}/topology)와 A03/A04 topologyHints 검증 */
@SpringBootTest
@AutoConfigureMockMvc
@Import(TestcontainersConfiguration.class)
class TopologyTest {

    static final JsonMapper JSON = JsonMapper.builder().build();

    @Autowired
    MockMvc mvc;

    @Autowired
    JdbcTemplate jdbc;

    UUID projectId;
    UUID drawingId;

    @BeforeEach
    void setupProject() throws Exception {
        String body = mvc.perform(post("/api/projects")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"name\": \"배관 잇기 시험\"}"))
                .andExpect(status().isCreated())
                .andReturn().getResponse().getContentAsString();
        projectId = UUID.fromString(JSON.readTree(body).get("projectId").asString());
        drawingId = UUID.randomUUID();
        jdbc.update("""
                INSERT INTO document (id, project_id, role, object_key, file_name, file_size, request_id, request_hash)
                VALUES (?, ?, 'DRAWING', ?, 'a.dxf', 10, ?, 'h')""",
                drawingId, projectId, "projects/%s/uploads/%s.dxf".formatted(projectId, drawingId), UUID.randomUUID());
    }

    @Test
    void topologyReturnsOriginalPipeNotesAndExistingEndpointFromSavedAnalysis() throws Exception {
        UUID analysisId = insertAnalysis("REVIEW", null, """
                {"pipeNotes":[{"id":"note-1","handle":"A1","text":"기존 냉매배관에 연결","point":[1000.01,2000.0],
                  "layer":"NOTE","kind":"EXISTING_CONNECTION","medium":"REFRIGERANT","status":"ATTACHED",
                  "terminal":[1200.0,2200.0],"systemKey":"PIPE-1","reason":"기존 배관 구간 길이 확인 필요","source":"CODE"}]}
                """);
        insertGraph(analysisId, "PIPE-1", """
                {"mmPerUnit":1000.0,"holdReason":"NO_OUTDOOR","pipes":[{"points":[[1.2,2.2],[2,2.2]]}],
                 "terminals":[{"x":1.2,"y":2.2,"kind":"EXISTING_PIPE"}]}
                """);
        mvc.perform(get("/api/analyses/{id}/topology", analysisId))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.pipeNotes[0].text").value("기존 냉매배관에 연결"))
                .andExpect(jsonPath("$.pipeNotes[0].point[0]").value(1000.01))
                .andExpect(jsonPath("$.pipeNotes[0].terminal[0]").value(1200.0))
                .andExpect(jsonPath("$.fragments[0].terminals[0].kind").value("EXISTING_PIPE"));
    }

    @Test
    void getTopologyReturnsMmFragmentsBoundsAndUnmatchedMeta() throws Exception {
        UUID analysisId = insertAnalysis("REVIEW", null, "{\"unmatchedLinkHints\": 2, \"unmatchedUnitHints\": 1}");
        insertGraph(analysisId, "ODU-1", """
                {"mmPerUnit": 1000.0,
                 "root": {"type": "INDOOR", "targetKey": "idu-1", "segmentKey": "seg-1"},
                 "automaticLinks": [{"id":"AUTO-1234567890abcdef","from":[1000,2000],"to":[4000,2000],"floors":-2,
                   "reason":"이름표 1번", "handles":["A","B"]}],
                 "systemNames": ["1"],
                 "pipes": [{"points": [[1.0, 2.0], [4.0, 2.0]]}],
                 "terminals": [{"x": 1.0, "y": 2.0, "kind": "OUTDOOR"}, {"x": 4.0, "y": 2.0, "kind": "INDOOR"}],
                 "candidates": [{"x": 1.00001, "y": 2.0, "kind": "OUTDOOR"}, {"x": 4.0, "y": 2.0, "kind": "INDOOR"}]}""");
        insertGraph(analysisId, "PIPE-1", """
                {"mmPerUnit": 1000.0, "holdReason": "NO_OUTDOOR",
                 "excludedAutomaticLinks": [{"id":"AUTO-abcdef1234567890","from":[6000,1000],"to":[4000,2000],
                   "floors":1,"reason":"이름표 2번", "handles":["C","D"]}],
                 "pipes": [{"points": [[6.0, 1.0], [8.0, 1.0]]}],
                 "terminals": [{"x": 6.0, "y": 1.0, "kind": "OPEN"}],
                 "suggestions": [{"from":[6000,1000],"to":[6360,1000],"candidate":"GAP-1234567890abcdef","floors":0},
                    {"from":[6000,1000],"to":[4000,2000],"candidate":"RISER-1234567890abcdef","floors":-3,
                     "strong":false,"choiceGroup":"RISER-1234567890abcdee","reason":"이름표 2번",
                     "evidence":[[12000,3500]],"evidenceHandles":["C","D"],"fromLabel":"옥상 실외기","toLabel":"2층 실내기"}],
                 "candidates": [{"x": 8.0, "y": 1.0, "kind": "UNIT"}]}""");

        mvc.perform(get("/api/analyses/{id}/topology", analysisId))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.unmatchedLinkHints").value(2))
                .andExpect(jsonPath("$.unmatchedUnitHints").value(1))
                .andExpect(jsonPath("$.bounds.minX").value(1000.0))
                .andExpect(jsonPath("$.bounds.minY").value(1000.0))
                .andExpect(jsonPath("$.bounds.maxX").value(8000.0))
                .andExpect(jsonPath("$.bounds.maxY").value(2000.0))
                .andExpect(jsonPath("$.fragments", hasSize(2)))
                .andExpect(jsonPath("$.fragments[0].systemKey").value("ODU-1"))
                .andExpect(jsonPath("$.fragments[0].holdReason").value(nullValue()))
                .andExpect(jsonPath("$.fragments[0].indoorUnitCount").value(1))
                .andExpect(jsonPath("$.fragments[0].automaticLinks[0].id").value("AUTO-1234567890abcdef"))
                .andExpect(jsonPath("$.fragments[0].automaticLinks[0].floors").value(-2))
                .andExpect(jsonPath("$.fragments[0].automaticLinks[0].from[0]").value(1000.0))
                .andExpect(jsonPath("$.fragments[0].systemNames[0]").value("1"))
                .andExpect(jsonPath("$.fragments[0].units[0].x").value(1000.01))
                .andExpect(jsonPath("$.fragments[1].systemKey").value("PIPE-1"))
                .andExpect(jsonPath("$.fragments[1].holdReason").value("NO_OUTDOOR"))
                .andExpect(jsonPath("$.fragments[1].indoorUnitCount").value(0))
                .andExpect(jsonPath("$.fragments[1].excludedAutomaticLinks[0].id").value("AUTO-abcdef1234567890"))
                .andExpect(jsonPath("$.fragments[1].excludedAutomaticLinks[0].reason").value("이름표 2번"))
                .andExpect(jsonPath("$.fragments[1].terminals[0].kind").value("OPEN"))
                .andExpect(jsonPath("$.fragments[0].suggestions", hasSize(0)))
                .andExpect(jsonPath("$.fragments[1].suggestions[0].to[0]").value(6360.0))
                .andExpect(jsonPath("$.fragments[1].suggestions[0].candidate").value("GAP-1234567890abcdef"))
                .andExpect(jsonPath("$.fragments[1].suggestions[1].floors").value(-3))
                .andExpect(jsonPath("$.fragments[1].suggestions[1].choiceGroup").value("RISER-1234567890abcdee"))
                .andExpect(jsonPath("$.fragments[1].suggestions[1].evidence[0][0]").value(12000.0))
                .andExpect(jsonPath("$.fragments[1].suggestions[1].evidenceHandles[1]").value("D"))
                .andExpect(jsonPath("$.fragments[1].units[0].kind").value("UNIT"));
    }

    @Test
    void getTopologyHandlesNullMetaAndEmptyGraphs() throws Exception {
        UUID analysisId = insertAnalysis("REVIEW", null, null);
        mvc.perform(get("/api/analyses/{id}/topology", analysisId))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.unmatchedLinkHints").value(0))
                .andExpect(jsonPath("$.unmatchedUnitHints").value(0))
                .andExpect(jsonPath("$.bounds.minX").value(0.0))
                .andExpect(jsonPath("$.bounds.maxX").value(0.0))
                .andExpect(jsonPath("$.fragments", hasSize(0)));
    }

    @Test
    void getTopologyChecksAuthOwnershipThenReadinessStateAndStage() throws Exception {
        UUID queued = insertAnalysis("QUEUED", null, null);
        UUID running = insertAnalysis("RUNNING", null, null);
        UUID layerRoles = insertAnalysis("REVIEW", "LAYER_ROLES", null);
        UUID otherStage = insertAnalysis("REVIEW", "SOME_STAGE", null);
        UUID failed = insertAnalysis("FAILED", null, null);
        UUID ready = insertAnalysis("REVIEW", null, null);

        // 미인증 401
        mvc.perform(get("/api/analyses/{id}/topology", ready).with(anonymous()))
                .andExpect(status().isUnauthorized())
                .andExpect(jsonPath("$.code").value("UNAUTHENTICATED"));

        // 없는 분석 404
        mvc.perform(get("/api/analyses/{id}/topology", UUID.randomUUID()))
                .andExpect(status().isNotFound())
                .andExpect(jsonPath("$.code").value("NOT_FOUND"));

        // 타인의 RUNNING 분석은 상태(409)보다 소유자 검사(403)가 먼저다
        var stranger = new UsernamePasswordAuthenticationToken(
                new LoginUser(UUID.randomUUID(), "other", "타인", Role.USER), null,
                List.of(new SimpleGrantedAuthority("ROLE_USER")));
        mvc.perform(get("/api/analyses/{id}/topology", running).with(authentication(stranger)))
                .andExpect(status().isForbidden())
                .andExpect(jsonPath("$.code").value("FORBIDDEN"));

        // 소유자의 미완료/LAYER_ROLES/기타 stage는 409 ANALYSIS_NOT_READY
        mvc.perform(get("/api/analyses/{id}/topology", layerRoles))
                .andExpect(status().isConflict())
                .andExpect(jsonPath("$.code").value("ANALYSIS_NOT_READY"))
                .andExpect(jsonPath("$.currentState").value("REVIEW"));
        mvc.perform(get("/api/analyses/{id}/topology", otherStage))
                .andExpect(status().isConflict())
                .andExpect(jsonPath("$.code").value("ANALYSIS_NOT_READY"))
                .andExpect(jsonPath("$.currentState").value("REVIEW"));
        mvc.perform(get("/api/analyses/{id}/topology", queued))
                .andExpect(status().isConflict())
                .andExpect(jsonPath("$.code").value("ANALYSIS_NOT_READY"))
                .andExpect(jsonPath("$.currentState").value("QUEUED"));
        mvc.perform(get("/api/analyses/{id}/topology", running))
                .andExpect(status().isConflict())
                .andExpect(jsonPath("$.code").value("ANALYSIS_NOT_READY"))
                .andExpect(jsonPath("$.currentState").value("RUNNING"));
        mvc.perform(get("/api/analyses/{id}/topology", failed))
                .andExpect(status().isConflict())
                .andExpect(jsonPath("$.code").value("ANALYSIS_NOT_READY"))
                .andExpect(jsonPath("$.currentState").value("FAILED"));

        // REVIEW + stage=null은 200
        mvc.perform(get("/api/analyses/{id}/topology", ready))
                .andExpect(status().isOk());
    }

    @Test
    void a03StoresTopologyHintsAndA04ReturnsNormalizedArraysAndLegacyNull() throws Exception {
        // links만 보내도 A04는 links와 units를 모두 배열로 반환한다
        String req = """
                {"drawingId": "%s",
                 "layerRoles": {"PIPE": "REFRIGERANT_PIPE"},
                 "topologyHints": {"links": [{"from": [1000.0, 2000.0], "to": [3500.0, 2000.0], "floors": 2}],
                   "excludedAutoLinks":["AUTO-1234567890abcdef"]},
                 "requestId": "%s"}""".formatted(drawingId, UUID.randomUUID());
        String created = mvc.perform(post("/api/projects/{id}/analyses", projectId)
                        .contentType(MediaType.APPLICATION_JSON).content(req))
                .andExpect(status().isAccepted())
                .andReturn().getResponse().getContentAsString();
        String analysisId = JSON.readTree(created).get("analysisId").asString();

        mvc.perform(get("/api/analyses/{id}", analysisId))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.input.topologyHints.links", hasSize(1)))
                .andExpect(jsonPath("$.input.topologyHints.links[0].floors").value(2))
                .andExpect(jsonPath("$.input.topologyHints.excludedAutoLinks[0]").value("AUTO-1234567890abcdef"))
                .andExpect(jsonPath("$.input.topologyHints.units", hasSize(0)));

        // 기존 DB 행(input_json에 topologyHints 키 없음)도 A04가 null로 정상 반환한다
        UUID legacy = insertAnalysis("REVIEW", null, null);
        mvc.perform(get("/api/analyses/{id}", legacy))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.input.topologyHints").value(nullValue()));
    }

    @Test
    void a03StoresBothInstallationHeightsAndRejectsInvalidPairs() throws Exception {
        String base = """
                {"drawingId":"%s", "layerRoles":{"PIPE":"REFRIGERANT_PIPE"}, %s, "requestId":"%s"}
                """;
        String created = postAnalysis(base.formatted(drawingId, "\"branchHeightM\":3.2,\"indoorHeightM\":0", UUID.randomUUID()))
                .andExpect(status().isAccepted()).andReturn().getResponse().getContentAsString();
        mvc.perform(get("/api/analyses/{id}", JSON.readTree(created).get("analysisId").asString()))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.input.branchHeightM").value(3.2))
                .andExpect(jsonPath("$.input.indoorHeightM").value(0.0));
        for (String fields : List.of("\"branchHeightM\":3.2", "\"indoorHeightM\":0",
                "\"branchHeightM\":-1,\"indoorHeightM\":0", "\"branchHeightM\":3.2,\"indoorHeightM\":1e400",
                "\"branchHeightM\":3.2,\"indoorHeightM\":\"0\"")) {
            postAnalysis(base.formatted(drawingId, fields, UUID.randomUUID()))
                    .andExpect(status().isBadRequest()).andExpect(jsonPath("$.code").value("VALIDATION_FAILED"));
        }
    }

    @Test
    void a03StoresFloorHeightsAndRejectsInvalidRows() throws Exception {
        String base = """
                {"drawingId":"%s","layerRoles":{"PIPE":"REFRIGERANT_PIPE"},"floorHeights":%s,"requestId":"%s"}
                """;
        String first = "{\"level\":2,\"floor\":\"2층\",\"heightM\":3.1,\"source\":\"LATS\"}";
        String second = "{\"level\":3,\"floor\":\"3층\",\"heightM\":4.2,\"source\":\"MANUAL\"}";
        for (String rows : List.of("[" + first + "," + second + "]", "[]")) {
            String created = postAnalysis(base.formatted(drawingId, rows, UUID.randomUUID()))
                    .andExpect(status().isAccepted()).andReturn().getResponse().getContentAsString();
            var response = mvc.perform(get("/api/analyses/{id}", JSON.readTree(created).get("analysisId").asString()))
                    .andExpect(status().isOk()).andReturn().getResponse().getContentAsString();
            org.assertj.core.api.Assertions.assertThat(JSON.readTree(response).at("/input/floorHeights")).isEqualTo(JSON.readTree(rows));
        }
        for (String rows : List.of("[" + first + "," + first + "]", "[null]",
                "[{\"level\":2,\"floor\":\"2층\",\"heightM\":0}]",
                "[{\"level\":2,\"floor\":\"2층\",\"heightM\":1e400}]")) {
            postAnalysis(base.formatted(drawingId, rows, UUID.randomUUID()))
                    .andExpect(status().isBadRequest()).andExpect(jsonPath("$.code").value("VALIDATION_FAILED"));
        }
    }

    @Test
    void confirmedCandidatesRequireTheMatchingFloorKind() throws Exception {
        String req = """
                {"drawingId":"%s","layerRoles":{"PIPE":"REFRIGERANT_PIPE"},
                 "topologyHints":{"links":[{"from":[1,2],"to":[1,5],"floors":%d,"candidate":"%s"}]},
                 "requestId":"%s"}""";
        String id = "CONTACT-0123456789abcdef";
        postAnalysis(req.formatted(drawingId, 1, id, UUID.randomUUID())).andExpect(status().isBadRequest());
        postAnalysis(req.formatted(drawingId, 0, "unknown", UUID.randomUUID())).andExpect(status().isBadRequest());
        String created = postAnalysis(req.formatted(drawingId, 0, id, UUID.randomUUID()))
                .andExpect(status().isAccepted()).andReturn().getResponse().getContentAsString();
        mvc.perform(get("/api/analyses/{id}", JSON.readTree(created).get("analysisId").asString()))
                .andExpect(jsonPath("$.input.topologyHints.links[0].candidate").value(id));
        String riser = "RISER-0123456789abcdef";
        String crossFloor = postAnalysis(req.formatted(drawingId, -2, riser, UUID.randomUUID()))
                .andExpect(status().isAccepted()).andReturn().getResponse().getContentAsString();
        mvc.perform(get("/api/analyses/{id}", JSON.readTree(crossFloor).get("analysisId").asString()))
                .andExpect(jsonPath("$.input.topologyHints.links[0].candidate").value(riser))
                .andExpect(jsonPath("$.input.topologyHints.links[0].floors").value(-2));
    }

    @Test
    void a03ValidatesTopologyHintsBoundariesAndInvalidInputs() throws Exception {
        String roles = "\"layerRoles\": {\"PIPE\": \"REFRIGERANT_PIPE\"}";

        // 500건은 통과, 501건은 400 (links와 units 각각)
        String links500 = IntStream.range(0, 500)
                .mapToObj(i -> "{\"from\": [%d.0, 0.0], \"to\": [%d.0, 100.0], \"floors\": 0}".formatted(i, i))
                .collect(Collectors.joining(","));
        String links501 = links500 + ",{\"from\": [500.0, 0.0], \"to\": [500.0, 100.0], \"floors\": 0}";
        postAnalysis("{\"drawingId\": \"%s\", %s, \"topologyHints\": {\"links\": [%s]}, \"requestId\": \"%s\"}"
                .formatted(drawingId, roles, links500, UUID.randomUUID()))
                .andExpect(status().isAccepted());
        postAnalysis("{\"drawingId\": \"%s\", %s, \"topologyHints\": {\"links\": [%s]}, \"requestId\": \"%s\"}"
                .formatted(drawingId, roles, links501, UUID.randomUUID()))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.code").value("VALIDATION_FAILED"));

        String units500 = IntStream.range(0, 500)
                .mapToObj(i -> "{\"x\": %d.0, \"y\": 0.0, \"kind\": \"INDOOR\"}".formatted(i))
                .collect(Collectors.joining(","));
        String units501 = units500 + ",{\"x\": 500.0, \"y\": 0.0, \"kind\": \"INDOOR\"}";
        postAnalysis("{\"drawingId\": \"%s\", %s, \"topologyHints\": {\"units\": [%s]}, \"requestId\": \"%s\"}"
                .formatted(drawingId, roles, units500, UUID.randomUUID()))
                .andExpect(status().isAccepted());
        postAnalysis("{\"drawingId\": \"%s\", %s, \"topologyHints\": {\"units\": [%s]}, \"requestId\": \"%s\"}"
                .formatted(drawingId, roles, units501, UUID.randomUUID()))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.code").value("VALIDATION_FAILED"));

        // null 원소, 좌표 길이 != 2, 비유한값(1e400 -> Infinity), 소수 floors, 범위 밖 floors 모두 400
        List<String> invalidHints = List.of(
                "{\"links\": [null]}",
                "{\"units\": [null]}",
                "{\"links\": [{\"from\": [1.0], \"to\": [2.0, 3.0], \"floors\": 0}]}",
                "{\"links\": [{\"from\": [1.0, 2.0, 3.0], \"to\": [2.0, 3.0], \"floors\": 0}]}",
                "{\"links\": [{\"from\": [1e400, 0.0], \"to\": [2.0, 3.0], \"floors\": 0}]}",
                "{\"links\": [{\"from\": [0.0, 1.0], \"to\": [2.0, 1e400], \"floors\": 0}]}",
                "{\"units\": [{\"x\": 1e400, \"y\": 0.0, \"kind\": \"OUTDOOR\"}]}",
                "{\"units\": [{\"x\": 0.0, \"y\": -1e400, \"kind\": \"OUTDOOR\"}]}",
                "{\"links\": [{\"from\": [0.0, 0.0], \"to\": [1.0, 1.0], \"floors\": 1.5}]}",
                "{\"links\": [{\"from\": [0.0, 0.0], \"to\": [1.0, 1.0], \"floors\": 101}]}",
                "{\"links\": [{\"from\": [0.0, 0.0], \"to\": [1.0, 1.0], \"floors\": -101}]}",
                "{\"units\": [{\"x\": 0.0, \"y\": 0.0, \"kind\": \"UNIT\"}]}"
        );
        for (String bad : invalidHints) {
            JsonNode resp = JSON.readTree(postAnalysis(
                    "{\"drawingId\": \"%s\", %s, \"topologyHints\": %s, \"requestId\": \"%s\"}"
                            .formatted(drawingId, roles, bad, UUID.randomUUID()))
                    .andExpect(status().isBadRequest())
                    .andReturn().getResponse().getContentAsString());
            assertThat(resp.path("code").asString()).as(bad).isEqualTo("VALIDATION_FAILED");
        }
    }

    @Test
    void comparisonScopeUsesDrawingAndEquipmentHandles() throws Exception {
        UUID id = insertAnalysis("REVIEW", null, null);
        insertGraph(id, "ODU-1", """
                {"root":{"type":"INDOOR"}, "nodes":[{"kind":"INDOOR","handle":"I"},{"kind":"OUTDOOR","handle":"O"}]}""");
        insertGraph(id, "PIPE-1", "{}");
        String key = com.latser.common.Skeleton.sha256Hex(drawingId + "|O|I");
        mvc.perform(get("/api/analyses/{id}", id))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.systems[0].comparisonKey").value(key))
                .andExpect(jsonPath("$.systems[1].comparisonKey").value(nullValue()));
        UUID boq = UUID.randomUUID();
        jdbc.update("""
                INSERT INTO document (id, project_id, role, object_key, file_name, file_size, request_id, request_hash)
                VALUES (?, ?, 'BOQ', ?, 'b.pdf', 10, ?, 'h')""", boq, projectId, boq.toString(), UUID.randomUUID());
        String body = """
                {"drawingId":"%s","documentIds":["%s"],"layerRoles":{"PIPE":"REFRIGERANT_PIPE"},
                 "requestId":"%s","comparisonSystemKeys":%s}""";
        for (String bad : new String[]{"[]", "[null]", "[\"bad\"]", "[\"" + key + "\",\"" + key + "\"]"}) {
            postAnalysis(body.formatted(drawingId, boq, UUID.randomUUID(), bad)).andExpect(status().isBadRequest());
        }
        String accepted = postAnalysis(body.formatted(drawingId, boq, UUID.randomUUID(), "[\"" + key + "\"]"))
                .andExpect(status().isAccepted()).andReturn().getResponse().getContentAsString();
        mvc.perform(get("/api/analyses/{id}", JSON.readTree(accepted).get("analysisId").asString()))
                .andExpect(jsonPath("$.input.comparisonSystemKeys[0]").value(key));
    }

    private org.springframework.test.web.servlet.ResultActions postAnalysis(String body) throws Exception {
        return mvc.perform(post("/api/projects/{id}/analyses", projectId)
                .contentType(MediaType.APPLICATION_JSON).content(body));
    }

    private UUID insertAnalysis(String state, String stage, String topologyMetaJson) {
        UUID id = UUID.randomUUID();
        String inputJson = """
                {"drawingId": "%s", "documentIds": [], "scope": {"building": null, "floors": null},
                 "unit": null, "scale": null, "pipingMode": "NEW_ROUTE", "floorCount": null,
                 "floorHeightM": null, "layerRoles": {"PIPE": "REFRIGERANT_PIPE"}}""".formatted(drawingId);
        jdbc.update("""
                INSERT INTO analysis (id, project_id, drawing_id, input_json, request_id, request_hash, state, stage, topology_meta_json)
                VALUES (?, ?, ?, ?::jsonb, ?, 'h', ?, ?, ?::jsonb)""",
                id, projectId, drawingId, inputJson, UUID.randomUUID(), state, stage, topologyMetaJson);
        return id;
    }

    private void insertGraph(UUID analysisId, String systemKey, String graphJson) {
        jdbc.update("INSERT INTO system_graph (id, analysis_id, system_key, graph_json) VALUES (?, ?, ?, ?::jsonb)",
                UUID.randomUUID(), analysisId, systemKey, graphJson);
    }
}
