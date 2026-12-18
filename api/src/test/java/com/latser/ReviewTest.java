package com.latser;

import com.latser.auth.LoginUser;
import com.latser.auth.Role;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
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

import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.Callable;
import java.util.concurrent.Executors;
import java.util.stream.IntStream;

import static org.assertj.core.api.Assertions.assertThat;
import static org.hamcrest.Matchers.contains;
import static org.hamcrest.Matchers.hasSize;
import static org.hamcrest.Matchers.nullValue;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.authentication;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.patch;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/** 검토 항목 조회(A04)와 저장(A05). 분석 결과는 워커 대신 SQL로 만든다 */
@SpringBootTest
@AutoConfigureMockMvc
@Import(TestcontainersConfiguration.class)
class ReviewTest {

    static final JsonMapper JSON = JsonMapper.builder().build();
    static final String LENGTH = "{\"valueType\": \"SEGMENT_LENGTH\", \"lengthKind\": \"PLANAR\", \"lengthM\": %s, \"elbowCount\": %s}";
    static final String HEIGHT = "{\"valueType\": \"SEGMENT_HEIGHT\", \"heightDiffM\": %s}";
    static final String UNIT = "{\"valueType\": \"DRAWING_UNIT\", \"unit\": %s, \"scale\": null}";
    /** 워커가 장비 항목의 원본에 함께 저장하는 형식 글자와 LG 모델 후보 */
    static final String INDOOR = """
            {"valueType": "EQUIPMENT", "elementKind": "INDOOR_UNIT", "tag": "실내기1", "model": "AM072", "capacityKw": 7.2,
             "requirements": {"heatingKw": 8.1, "powerSupply": "1/2/220/60", "refrigerant": "R410A", "ambiguous": false,
                              "documentModel": "RNW072QT2S", "documentNotes": ["내역서 3쪽 / 지정 모델 RNW072QT2S"]},
             "typeText": "4방향 천장카세트형", "modelCandidates": [
               {"model": "RNW072PA2S", "name": "천장형 카세트 4Way 듀얼베인", "coolingKw": 7.2, "reason": "TYPE_UNKNOWN",
                "aiType": "천장형 카세트 4Way 듀얼베인", "aiAgreed": true}]}""";
    static final String OUTDOOR = "{\"valueType\": \"EQUIPMENT\", \"elementKind\": \"OUTDOOR_UNIT\", \"tag\": null, \"model\": null, \"capacityKw\": null}";
    static final String GRAPH = """
            {"mmPerUnit": 1000.0, "outdoor": {"targetKey": "odu", "tag": "실외기1", "model": null},
             "root": {"type": "INDOOR", "targetKey": "idu-1", "segmentKey": "seg-1", "tag": "실내기1"},
             "nodes": [{"targetKey": "odu", "kind": "OUTDOOR", "handle": "A1", "layer": "UNIT", "x": 1.0, "y": 2.0},
                       {"targetKey": "idu-1", "kind": "INDOOR", "handle": "A2", "layer": "UNIT", "x": 5.0, "y": 8.0}],
             "segments": [{"targetKey": "seg-1", "from": "odu", "to": "idu-1", "points": [[1.0, 2.0], [5.0, 2.0], [5.0, 8.0]], "riserFloors": null},
                          {"targetKey": "seg-2", "from": "odu", "to": "idu-1", "points": [], "riserFloors": 0, "estimated": ["pairedPlanar", "installationHeightMissing"]},
                          {"targetKey": "seg-3", "from": "odu", "to": "idu-1", "points": [], "riserFloors": 1, "estimated": ["riserElbows"]}]}""";

    @Autowired
    MockMvc mvc;

    @Autowired
    JdbcTemplate jdbc;

    UUID projectId;
    UUID drawing;
    UUID analysis;
    Map<String, UUID> item;
    UUID cadRef;

    @BeforeEach
    void analyzed() throws Exception {
        projectId = project();
        drawing = UUID.randomUUID();
        jdbc.update("""
                INSERT INTO document (id, project_id, role, object_key, file_name, file_size, request_id, request_hash)
                VALUES (?, ?, 'DRAWING', ?, 'a.dxf', 10, ?, 'seed')""", drawing, projectId, "k/" + drawing, UUID.randomUUID());
        analysis = UUID.randomUUID();
        jdbc.update("""
                INSERT INTO analysis (id, project_id, drawing_id, input_json, request_id, request_hash, state, compare_attempt_no)
                VALUES (?, ?, ?, ?::jsonb, ?, 'h', 'REVIEW', 2)""", analysis, projectId, drawing,
                "{\"drawingId\": \"%s\", \"documentIds\": [], \"scope\": {}, \"pipingMode\": \"NEW_ROUTE\"}".formatted(drawing),
                UUID.randomUUID());
        jdbc.update("INSERT INTO drawing_layer (analysis_id, layer_name, entity_counts, text_samples) VALUES (?, 'PIPE', '{}', '[]')", analysis);
        UUID odu1 = system("ODU-1", GRAPH);
        UUID odu10 = system("ODU-10", "{}");
        system("ODU-2", "{}");
        cadRef = UUID.randomUUID();
        jdbc.update("INSERT INTO source_ref (id, document_id, kind, location_json) VALUES (?, ?, 'CAD', ?::jsonb)", cadRef, drawing,
                "{\"handle\": \"A1\", \"layer\": \"UNIT\", \"x\": 1.0, \"y\": 2.0, \"unit\": \"m\"}");
        item = new HashMap<>();
        item(odu1, "ODU-1:odu", "CAD_VALUE", "HELD", OUTDOOR, "CAD_UNREADABLE", true);
        jdbc.update("UPDATE review_item SET source_ref_ids = ?::jsonb WHERE id = ?", "[\"" + cadRef + "\"]", item.get("ODU-1:odu"));
        item(odu1, "ODU-1:idu-1", "CAD_VALUE", "PENDING", INDOOR, null, true);
        item(odu1, "ODU-1:seg-10:length", "CAD_VALUE", "HELD", LENGTH.formatted("9.0", "1"), "NEEDS_UNIT", true);
        item(odu1, "ODU-1:seg-2:length", "CAD_VALUE", "PENDING", LENGTH.formatted("1.1", "0"), null, true);
        item(odu1, "ODU-1:seg-1:length", "CAD_VALUE", "PENDING", LENGTH.formatted("2.2", "3"), null, true);
        item(odu1, "ODU-1:seg-1:height", "CAD_VALUE", "HELD", HEIGHT.formatted("null"), "NEEDS_FLOOR_HEIGHT", true);
        item(odu1, "ODU-1:seg-1:diameter", "CAD_VALUE", "PENDING",
                "{\"valueType\": \"SEGMENT_DIAMETER\", \"liquidMm\": null, \"gasMm\": null, \"legendSymbol\": null}", null, false);
        item(odu1, "ODU-1:unit", "CAD_VALUE", "HELD", UNIT.formatted("null"), "CAD_UNREADABLE", true);
        item(odu10, "ODU-10:seg-1:length", "CAD_VALUE", "PENDING", LENGTH.formatted("5.0", "0"), null, true);
        item(null, "legend:B", "LEGEND", "PENDING",
                "{\"valueType\": \"LEGEND\", \"symbol\": \"B\", \"liquidMm\": 9.52, \"gasMm\": 9.52, \"model\": null, \"description\": null}", null, false);
    }

    private UUID project() throws Exception {
        return UUID.fromString(JSON.readTree(mvc.perform(post("/api/projects").contentType(MediaType.APPLICATION_JSON)
                .content("{\"name\": \"검토 시험\"}")).andReturn().getResponse().getContentAsString()).get("projectId").asString());
    }

    private UUID system(String key, String graph) {
        UUID id = UUID.randomUUID();
        jdbc.update("INSERT INTO system_graph (id, analysis_id, system_key, graph_json) VALUES (?, ?, ?, ?::jsonb)", id, analysis, key, graph);
        return id;
    }

    private void item(UUID system, String target, String kind, String status, String original, String hold, boolean required) {
        UUID id = UUID.randomUUID();
        jdbc.update("""
                INSERT INTO review_item (id, analysis_id, system_graph_id, target_key, kind, status, original_json, hold_code, shd_required)
                VALUES (?, ?, ?, ?, ?, ?, ?::jsonb, ?, ?)""", id, analysis, system, target, kind, status, original, hold, required);
        item.put(target, id);
    }

    private ResultActions view(String query) throws Exception {
        return mvc.perform(get("/api/analyses/" + analysis + query)).andExpect(status().isOk());
    }

    private ResultActions save(int version, String... changes) throws Exception {
        return mvc.perform(patch("/api/analyses/" + analysis + "/reviews").contentType(MediaType.APPLICATION_JSON)
                .content("{\"reviewVersion\": %d, \"items\": [%s]}".formatted(version, String.join(",", changes))));
    }

    private String change(String action, String target, String more) {
        return "{\"action\": \"%s\", \"itemId\": \"%s\", \"reason\": \"시험 %s\"%s}".formatted(action, item.get(target), action, more);
    }

    private String value(String json) {
        return ", \"value\": " + json;
    }

    private JsonNode found(String target) throws Exception {
        JsonNode items = JSON.readTree(view("?systemKey=ODU-1&limit=200").andReturn().getResponse().getContentAsString()).get("reviewItems");
        return items.valueStream().filter(i -> i.get("targetKey").asString().equals(target)).findFirst().orElseThrow();
    }

    @Test
    void comparisonUsesExistingReviewContractWithOptionalOriginalFields() throws Exception {
        item(null, "compare:legacy", "COMPARISON", "PENDING",
                "{\"valueType\":\"COMPARISON\",\"drawingValue\":\"3\",\"documentValue\":\"2\"}", null, false);
        item(null, "compare:held", "COMPARISON", "HELD", """
                {"valueType":"COMPARISON","kind":"INDOOR_UNIT","model":"AM072","capacityKw":6.0,"reason":"내역서 일부를 읽지 못함"}
                """, null, false);
        jdbc.update("UPDATE review_item SET verdict = 'NOT_COMPARABLE' WHERE id = ?", item.get("compare:held"));
        jdbc.update("UPDATE analysis SET error_code = 'OPTIONAL_DOC_FAILED', suggested_inputs_json = ?::jsonb WHERE id = ?",
                "{\"pipingMode\":{\"value\":\"REUSE_PIPE\",\"evidenceText\":\"기존 배관\",\"sourceRefId\":\"%s\"}}".formatted(cadRef), analysis);

        view("?limit=200").andExpect(jsonPath("$.errorCode").value("OPTIONAL_DOC_FAILED"))
                .andExpect(jsonPath("$.suggestedInputs.pipingMode.sourceRefId").value(cadRef.toString()));
        JsonNode held = found("compare:held");
        assertThat(held.get("verdict").asString()).isEqualTo("NOT_COMPARABLE");
        assertThat(held.get("original").get("kind").asString()).isEqualTo("INDOOR_UNIT");
        assertThat(held.get("original").get("model").asString()).isEqualTo("AM072");
        assertThat(held.get("original").get("capacityKw").asDouble()).isEqualTo(6.0);
        assertThat(held.get("original").get("reason").asString()).isEqualTo("내역서 일부를 읽지 못함");
        assertThat(found("compare:legacy").get("original").get("drawingValue").asString()).isEqualTo("3");
        assertThat(found("compare:legacy").get("original").path("capacityKw").isNull()).isTrue();
    }

    @Test
    void systemKeyGivesItsItemsAndPreview() throws Exception {
        view("?systemKey=ODU-1")
                .andExpect(jsonPath("$.reviewItems[*].targetKey", contains("ODU-1:idu-1", "ODU-1:odu", "ODU-1:seg-1:diameter",
                        "ODU-1:seg-1:height", "ODU-1:seg-1:length", "ODU-1:seg-2:length", "ODU-1:seg-10:length", "ODU-1:unit", "legend:B")))
                .andExpect(jsonPath("$.reviewItems[*].elementId", contains("idu-1", "odu", "seg-1", "seg-1", "seg-1", "seg-2", "seg-10", null, null)))
                .andExpect(jsonPath("$.nextCursor").value(nullValue()))
                .andExpect(jsonPath("$.reviewItems[0].typeText").value("4방향 천장카세트형"))
                .andExpect(jsonPath("$.reviewItems[0].requirements.heatingKw").value(8.1))
                .andExpect(jsonPath("$.reviewItems[0].requirements.powerSupply").value("1/2/220/60"))
                .andExpect(jsonPath("$.reviewItems[0].requirements.ambiguous").value(false))
                .andExpect(jsonPath("$.reviewItems[0].requirements.documentModel").value("RNW072QT2S"))
                .andExpect(jsonPath("$.reviewItems[0].requirements.documentNotes[0]").value("내역서 3쪽 / 지정 모델 RNW072QT2S"))
                .andExpect(jsonPath("$.reviewItems[0].original.requirements").doesNotExist())
                .andExpect(jsonPath("$.reviewItems[0].modelCandidates[0].model").value("RNW072PA2S"))
                .andExpect(jsonPath("$.reviewItems[0].modelCandidates[0].aiAgreed").value(true))
                .andExpect(jsonPath("$.reviewItems[0].original.modelCandidates").doesNotExist())
                .andExpect(jsonPath("$.reviewItems[1].modelCandidates").isEmpty())
                .andExpect(jsonPath("$.reviewItems[1].holdCode").value("CAD_UNREADABLE"))
                .andExpect(jsonPath("$.reviewItems[1].sourceRefs[0].kind").value("CAD"))
                .andExpect(jsonPath("$.reviewItems[1].sourceRefs[0].sourceRefId").value(cadRef.toString()))
                .andExpect(jsonPath("$.reviewItems[1].sourceRefs[0].documentId").value(drawing.toString()))
                .andExpect(jsonPath("$.reviewItems[1].sourceRefs[0].handle").value("A1"))
                .andExpect(jsonPath("$.reviewItems[2].modelCandidates").value(nullValue()))
                .andExpect(jsonPath("$.reviewItems[2].lastRevision").value(nullValue()))
                // 좌표는 m 도면이라 1000배다. 선 좌표가 없는 구간은 두 장비를 잇는다
                .andExpect(jsonPath("$.preview.systemKey").value("ODU-1"))
                .andExpect(jsonPath("$.preview.hasBackground").value(false))
                .andExpect(jsonPath("$.preview.bounds.minX").value(1000.0)).andExpect(jsonPath("$.preview.bounds.minY").value(2000.0))
                .andExpect(jsonPath("$.preview.bounds.maxX").value(5000.0)).andExpect(jsonPath("$.preview.bounds.maxY").value(8000.0))
                .andExpect(jsonPath("$.preview.elements[*].elementId", contains("seg-1", "seg-2", "seg-3", "odu", "idu-1")))
                .andExpect(jsonPath("$.preview.elements[0].points", hasSize(3)))
                .andExpect(jsonPath("$.preview.elements[0].riserElbowsEstimated").value(true))
                .andExpect(jsonPath("$.preview.elements[0].estimated[0]").value("installationHeightUnverified"))
                .andExpect(jsonPath("$.preview.elements[1].points", contains(List.of(1000.0, 2000.0), List.of(5000.0, 8000.0))))
                .andExpect(jsonPath("$.preview.elements[1].riserElbowsEstimated").value(nullValue()))
                .andExpect(jsonPath("$.preview.elements[1].estimated[1]").value("installationHeightMissing"))
                .andExpect(jsonPath("$.preview.elements[1].fromNodeId").value("odu"))
                // 층 수를 아는 구간도 입상 엘보를 추정했다고 적혀 있으면 true다
                .andExpect(jsonPath("$.preview.elements[2].riserElbowsEstimated").value(true))
                .andExpect(jsonPath("$.preview.elements[3].elementKind").value("OUTDOOR_UNIT"))
                .andExpect(jsonPath("$.preview.elements[3].tag").value("실외기1"))
                .andExpect(jsonPath("$.preview.elements[4].tag").value("실내기1"));
    }

    @Test
    void withoutSystemKeyOnlyItemsOfNoSystemAndSystemsAreGiven() throws Exception {
        view("")
                .andExpect(jsonPath("$.reviewItems[*].targetKey", contains("legend:B")))
                .andExpect(jsonPath("$.preview").value(nullValue()))
                .andExpect(jsonPath("$.systems[*].systemKey", contains("ODU-1", "ODU-2", "ODU-10")))
                .andExpect(jsonPath("$.systems[0].outdoorUnitTag").value("실외기1"))
                .andExpect(jsonPath("$.systems[0].pendingCount").value(4))
                .andExpect(jsonPath("$.systems[0].heldCount").value(4))
                .andExpect(jsonPath("$.systems[0].shdRequiredUnconfirmedCount").value(7))
                // 보류한 seg-10의 9.0 m는 더하지 않는다
                .andExpect(jsonPath("$.systems[0].lengthSummaries", hasSize(1)))
                .andExpect(jsonPath("$.systems[0].lengthSummaries[0].lengthKind").value("PLANAR"))
                .andExpect(jsonPath("$.systems[0].lengthSummaries[0].segmentCount").value(2))
                .andExpect(jsonPath("$.systems[0].lengthSummaries[0].totalLengthM").value(3.3))
                .andExpect(jsonPath("$.systems[1].lengthSummaries").isEmpty())
                .andExpect(jsonPath("$.systems[1].shdRequiredUnconfirmedCount").value(0));
        view("?systemKey=ODU-2").andExpect(jsonPath("$.preview").value(nullValue()));
        mvc.perform(get("/api/analyses/" + analysis + "?systemKey=ODU-9")).andExpect(status().isNotFound());
    }

    /** 실외기까지 이어지지 않은 계통은 배관과 종류를 아는 장비를 낸다 */
    @Test
    void heldSystemPreviewsItsPipesAndKnownUnits() throws Exception {
        system("ODU-3", """
                {"holdReason": "DISCONNECTED", "outdoor": {"targetKey": "odu", "tag": "실외기3"}, "segments": [],
                 "nodes": [{"targetKey": "odu", "kind": "OUTDOOR", "handle": "B1", "x": 0.0, "y": 0.0}],
                 "candidates": [{"handle": "B0", "kind": "UNIT", "x": 3.0, "y": 3.0}, {"handle": "B1", "kind": "OUTDOOR", "x": 0.0, "y": 0.0},
                                {"handle": "B2", "kind": "INDOOR", "x": 9.0, "y": 0.0}],
                 "pipes": [{"handle": "P1", "points": [[0.0, 0.0], [4.0, 0.0]]}, {"handle": "P2", "points": [[5.0, 0.0], [9.0, 0.0]]}]}""");
        view("?systemKey=ODU-3")
                .andExpect(jsonPath("$.preview.elements[*].elementId", contains("pipe-1", "pipe-2", "odu", "candidate-3")))
                .andExpect(jsonPath("$.preview.elements[3].elementKind").value("INDOOR_UNIT"))
                .andExpect(jsonPath("$.systems[2].systemKey").value("ODU-3"))
                .andExpect(jsonPath("$.systems[2].indoorUnitCount").value(1));
    }

    /** 모델을 골라도 SHD로 낼 연결이 없어 확정하지 않는다. 값은 고쳐 둘 수 있다 */
    @Test
    void untracedSystemIsNotConfirmed() throws Exception {
        item(system("ODU-3", "{}"), "ODU-3:odu", "CAD_VALUE", "HELD", OUTDOOR, "CAD_DISCONNECTED", true);
        String model = value("{\"valueType\": \"EQUIPMENT\", \"elementKind\": \"OUTDOOR_UNIT\", \"model\": \"RPUW082X9V\"}");
        save(0, change("CONFIRM", "ODU-3:odu", model)).andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.errors[0].field").value("items[0].itemId"));
        unchanged();
        save(0, change("EDIT", "ODU-3:odu", model)).andExpect(status().isOk());
        save(1, change("CONFIRM", "ODU-3:odu", "")).andExpect(status().isBadRequest());
        view("").andExpect(jsonPath("$.systems[2].shdRequiredUnconfirmedCount").value(1));
    }

    /** 모듈형 실외기는 합류부까지의 배관도 그린다 */
    @Test
    void previewsPipesBetweenOutdoorModules() throws Exception {
        system("ODU-4", """
                {"outdoor": {"targetKey": "odu"}, "root": {"type": "INDOOR", "targetKey": "idu-1"},
                 "nodes": [{"targetKey": "odu", "kind": "OUTDOOR", "x": 0.0, "y": 0.0}, {"targetKey": "idu-1", "kind": "INDOOR", "x": 9.0, "y": 0.0}],
                 "segments": [{"targetKey": "seg-1", "from": "odu", "to": "idu-1", "points": [[2.0, 0.0], [9.0, 0.0]],
                               "outdoorAssembly": {"fitting": "F", "feeds": [{"handle": "P1"}, {"handle": "P3", "points": [[0.0, 5.0], [2.0, 0.0]]}], "outlet": {"handle": "P3"}}}],
                 "pipes": [{"handle": "P1", "points": [[0.0, 0.0], [2.0, 0.0]]}, {"handle": "P2", "points": [[0.0, 5.0], [2.0, 0.0]]},
                           {"handle": "P3", "points": [[2.0, 0.0], [9.0, 0.0]]}]}""");
        view("?systemKey=ODU-4")
                .andExpect(jsonPath("$.preview.elements[*].elementId", contains("seg-1", "seg-1-feed-1", "seg-1-feed-2", "odu", "idu-1")))
                .andExpect(jsonPath("$.preview.elements[2].points", contains(List.of(0.0, 5.0), List.of(2.0, 0.0))))
                .andExpect(jsonPath("$.preview.bounds.maxY").value(5.0));
    }

    @Test
    void pagesAndFilters() throws Exception {
        List<String> seen = new ArrayList<>();
        String cursor = "";
        int pages = 0;
        do {
            JsonNode page = JSON.readTree(view("?systemKey=ODU-1&limit=4" + cursor).andReturn().getResponse().getContentAsString());
            page.get("reviewItems").forEach(i -> seen.add(i.get("targetKey").asString()));
            assertThat(page.get("preview").isNull()).isEqualTo(pages > 0);
            assertThat(page.get("systems").isEmpty()).isEqualTo(pages > 0);
            assertThat(page.get("layers").isEmpty()).isEqualTo(pages > 0);
            cursor = page.get("nextCursor").isNull() ? null : "&cursor=" + page.get("nextCursor").asString();
            pages++;
        } while (cursor != null);
        assertThat(pages).isEqualTo(3);
        assertThat(seen).hasSize(9).doesNotHaveDuplicates().endsWith("ODU-1:unit", "legend:B");

        view("?systemKey=ODU-1&status=HELD").andExpect(jsonPath("$.reviewItems[*].targetKey",
                contains("ODU-1:odu", "ODU-1:seg-1:height", "ODU-1:seg-10:length", "ODU-1:unit")));
        for (String broken : List.of("!!", "_w")) {          // base64가 아닌 값과 UTF-8이 아닌 바이트
            mvc.perform(get("/api/analyses/" + analysis).param("cursor", broken)).andExpect(status().isBadRequest())
                    .andExpect(jsonPath("$.errors[0].field").value("cursor"));
        }
    }

    @Test
    void savesEditConfirmAndHoldAsOneVersion() throws Exception {
        save(0, change("EDIT", "ODU-1:seg-1:height", value(HEIGHT.formatted("-3.5"))),
                change("CONFIRM", "ODU-1:seg-1:length", ""),
                change("CONFIRM", "ODU-1:idu-1", value("""
                        {"valueType": "EQUIPMENT", "elementKind": "INDOOR_UNIT", "model": "RNW072PA2S", "capacityKw": 7.2}""")),
                change("HOLD", "ODU-1:seg-2:length", ", \"manualEvidence\": {\"note\": \"현장 확인 예정\"}"))
                .andExpect(status().isOk()).andExpect(jsonPath("$.reviewVersion").value(1));

        JsonNode edited = found("ODU-1:seg-1:height");
        assertThat(edited.get("status").asString()).isEqualTo("PENDING");
        assertThat(edited.get("adopted").get("heightDiffM").asDouble()).isEqualTo(-3.5);
        assertThat(edited.get("original").get("heightDiffM").isNull()).isTrue();
        assertThat(edited.get("holdCode").isNull()).isTrue();

        JsonNode confirmed = found("ODU-1:seg-1:length");
        assertThat(confirmed.get("status").asString()).isEqualTo("CONFIRMED");
        assertThat(confirmed.get("adopted")).isEqualTo(confirmed.get("original"));
        assertThat(confirmed.get("lastRevision").get("revisionNo").asInt()).isEqualTo(1);
        assertThat(confirmed.get("lastRevision").get("reason").asString()).isEqualTo("시험 CONFIRM");
        assertThat(found("ODU-1:idu-1").get("adopted").get("model").asString()).isEqualTo("RNW072PA2S");
        assertThat(found("ODU-1:idu-1").get("original").get("model").asString()).isEqualTo("AM072");

        JsonNode held = found("ODU-1:seg-2:length");
        assertThat(held.get("status").asString()).isEqualTo("HELD");
        assertThat(held.get("holdCode").asString()).isEqualTo("USER_HELD");
        assertThat(held.get("holdReason").asString()).isEqualTo("시험 HOLD");
        assertThat(held.get("sourceRefs").get(0).get("kind").asString()).isEqualTo("MANUAL");
        assertThat(held.get("sourceRefs").get(0).get("note").asString()).isEqualTo("현장 확인 예정");
        assertThat(jdbc.queryForObject("SELECT compare_attempt_no FROM analysis WHERE id = ?", Integer.class, analysis)).isZero();

        // 보류를 풀고 확정하면 보류 사유가 사라지고 이력은 남는다. 수정한 값은 값 없이 확정해도 쓰인다
        save(1, change("CONFIRM", "ODU-1:seg-2:length", ""), change("CONFIRM", "ODU-1:seg-1:height", "")).andExpect(status().isOk());
        JsonNode released = found("ODU-1:seg-2:length");
        assertThat(released.get("holdCode").isNull() && released.get("holdReason").isNull()).isTrue();
        assertThat(found("ODU-1:seg-1:height").get("adopted").get("heightDiffM").asDouble()).isEqualTo(-3.5);
        JsonNode before = JSON.readTree(jdbc.queryForObject("SELECT before_json FROM review_revision WHERE item_id = ? AND revision_no = 2",
                String.class, item.get("ODU-1:seg-2:length")));
        assertThat(before.get("status").asString()).isEqualTo("HELD");
        assertThat(before.get("holdCode").asString()).isEqualTo("USER_HELD");
        view("").andExpect(jsonPath("$.systems[0].shdRequiredUnconfirmedCount").value(3));
    }

    @Test
    void addsEvidenceOfThisProjectOnly() throws Exception {
        save(0, change("HOLD", "ODU-1:unit", ", \"manualEvidence\": {\"note\": \"실측\"}"),
                change("HOLD", "ODU-1:seg-1:length", ", \"sourceRefIds\": [\"%s\"]".formatted(cadRef))).andExpect(status().isOk());
        String manual = found("ODU-1:unit").get("sourceRefs").get(0).get("sourceRefId").asString();
        // 이미 있는 근거는 지우지 않고 더한다
        save(1, change("HOLD", "ODU-1:odu", ", \"sourceRefIds\": [\"%s\", \"%s\"]".formatted(manual, manual))).andExpect(status().isOk());
        assertThat(found("ODU-1:odu").get("sourceRefs").size()).isEqualTo(2);

        // 다른 프로젝트의 근거와 어느 항목에도 없는 MANUAL 근거
        UUID otherProject = project();
        UUID otherDocument = UUID.randomUUID();
        jdbc.update("""
                INSERT INTO document (id, project_id, role, object_key, file_name, file_size, request_id, request_hash)
                VALUES (?, ?, 'DRAWING', ?, 'b.dxf', 10, ?, 'seed')""", otherDocument, otherProject, "k/" + otherDocument, UUID.randomUUID());
        UUID foreign = UUID.randomUUID();
        UUID loose = UUID.randomUUID();
        jdbc.update("INSERT INTO source_ref (id, document_id, kind, location_json) VALUES (?, ?, 'CAD', '{}')", foreign, otherDocument);
        jdbc.update("INSERT INTO source_ref (id, kind, location_json) VALUES (?, 'MANUAL', '{\"note\": \"남의 메모\"}')", loose);
        for (UUID ref : List.of(foreign, loose)) {
            save(2, change("HOLD", "ODU-1:odu", ", \"sourceRefIds\": [\"%s\"]".formatted(ref))).andExpect(status().isBadRequest())
                    .andExpect(jsonPath("$.errors[0].field").value("items[0].sourceRefIds"));
        }
    }

    @ParameterizedTest
    @CsvSource(delimiter = '|', value = {
            // 확정할 값이 비었다
            "CONFIRM | ODU-1:odu            |",
            "CONFIRM | ODU-1:unit           |",
            "CONFIRM | ODU-1:seg-1:height   |",
            "CONFIRM | ODU-1:idu-1          | {\"valueType\": \"EQUIPMENT\", \"elementKind\": \"INDOOR_UNIT\", \"model\": \" \"}",
            "CONFIRM | ODU-1:seg-1:length   | {\"valueType\": \"SEGMENT_LENGTH\", \"lengthKind\": \"PLANAR\", \"lengthM\": 1}",
            // 종류가 원본과 다르다
            "EDIT    | ODU-1:seg-1:height   | {\"valueType\": \"SEGMENT_LENGTH\", \"lengthKind\": \"PLANAR\", \"lengthM\": 1, \"elbowCount\": 0}",
            "CONFIRM | ODU-1:idu-1          | {\"valueType\": \"EQUIPMENT\", \"elementKind\": \"OUTDOOR_UNIT\", \"model\": \"RPUW082X9V\"}",
            // 범위 밖이다
            "EDIT    | ODU-1:seg-1:length   | {\"valueType\": \"SEGMENT_LENGTH\", \"lengthKind\": \"PLANAR\", \"lengthM\": 0.004, \"elbowCount\": 0}",
            "EDIT    | ODU-1:seg-1:length   | {\"valueType\": \"SEGMENT_LENGTH\", \"lengthKind\": \"PLANAR\", \"lengthM\": \"Infinity\", \"elbowCount\": 0}",
            "EDIT    | ODU-1:seg-1:length   | {\"valueType\": \"SEGMENT_LENGTH\", \"lengthKind\": \"PLANAR\", \"lengthM\": 1, \"elbowCount\": -1}",
            "EDIT    | ODU-1:seg-1:height   | {\"valueType\": \"SEGMENT_HEIGHT\", \"heightDiffM\": \"NaN\"}",
            "EDIT    | ODU-1:seg-1:diameter | {\"valueType\": \"SEGMENT_DIAMETER\", \"liquidMm\": -1, \"gasMm\": 15.88}",
            "EDIT    | ODU-1:seg-1:diameter | {\"valueType\": \"SEGMENT_DIAMETER\", \"liquidMm\": 0.004, \"gasMm\": 15.88}"})
    void unusableValueChangesNothing(String action, String target, String json) throws Exception {
        // 앞 항목이 맞아도 뒤 항목이 틀리면 둘 다 저장하지 않는다
        save(0, change("CONFIRM", "legend:B", ""), change(action, target, json == null ? "" : value(json)))
                .andExpect(status().isBadRequest()).andExpect(jsonPath("$.code").value("VALIDATION_FAILED"));
        unchanged();
    }

    @Test
    void wrongItemsChangeNothing() throws Exception {
        save(0, change("CONFIRM", "legend:B", ""), change("HOLD", "legend:B", "")).andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.errors[0].field").value("items[1].itemId"));
        save(0, change("CONFIRM", "legend:B", ""),
                "{\"action\": \"HOLD\", \"itemId\": \"%s\", \"reason\": \"없는 항목\"}".formatted(UUID.randomUUID()))
                .andExpect(status().isNotFound());
        unchanged();
    }

    private void unchanged() throws Exception {
        assertThat(jdbc.queryForObject("SELECT review_version FROM analysis WHERE id = ?", Integer.class, analysis)).isZero();
        assertThat(jdbc.queryForObject("SELECT count(*) FROM review_revision WHERE analysis_id = ?", Integer.class, analysis)).isZero();
        assertThat(found("legend:B").get("status").asString()).isEqualTo("PENDING");
    }

    @Test
    void staleVersionAndUnfinishedAnalysisAre409() throws Exception {
        save(0, change("CONFIRM", "legend:B", "")).andExpect(status().isOk());
        save(0, change("HOLD", "legend:B", "")).andExpect(status().isConflict())
                .andExpect(jsonPath("$.code").value("REVIEW_VERSION_CONFLICT"))
                .andExpect(jsonPath("$.currentReviewVersion").value(1));
        assertThat(found("legend:B").get("status").asString()).isEqualTo("CONFIRMED");
        jdbc.update("UPDATE analysis SET state = 'RUNNING' WHERE id = ?", analysis);
        save(1, change("HOLD", "legend:B", "")).andExpect(status().isConflict())
                .andExpect(jsonPath("$.code").value("ANALYSIS_NOT_READY"))
                .andExpect(jsonPath("$.currentState").value("RUNNING"));
    }

    @Test
    void onlyOneOfConcurrentSavesWins() throws Exception {
        LoginUser owner = jdbc.queryForObject("SELECT p.owner_id FROM project p WHERE p.id = ?",
                (rs, n) -> new LoginUser(rs.getObject(1, UUID.class), "seed", "", Role.USER), projectId);
        String body = "{\"reviewVersion\": 0, \"items\": [%s]}".formatted(change("CONFIRM", "legend:B", ""));
        Callable<Integer> one = () -> mvc.perform(patch("/api/analyses/" + analysis + "/reviews").contentType(MediaType.APPLICATION_JSON)
                .with(authentication(owner.authentication())).content(body)).andReturn().getResponse().getStatus();
        List<Integer> statuses = new ArrayList<>();
        try (var pool = Executors.newFixedThreadPool(4)) {
            for (var result : pool.invokeAll(IntStream.range(0, 4).mapToObj(i -> one).toList())) {
                statuses.add(result.get());
            }
        }
        assertThat(statuses).containsExactlyInAnyOrder(200, 409, 409, 409);
        assertThat(jdbc.queryForObject("SELECT count(*) FROM review_revision WHERE analysis_id = ?", Integer.class, analysis)).isEqualTo(1);
    }

    @Test
    void otherUserCannotSave() throws Exception {
        UUID id = UUID.randomUUID();
        jdbc.update("INSERT INTO app_user (id, auth_subject, role) VALUES (?, ?, 'VERIFIER')", id, "t" + id);
        mvc.perform(patch("/api/analyses/" + analysis + "/reviews").contentType(MediaType.APPLICATION_JSON)
                        .with(authentication(new LoginUser(id, "t" + id, "", Role.VERIFIER).authentication()))
                        .content("{\"reviewVersion\": 0, \"items\": [%s]}".formatted(change("CONFIRM", "legend:B", ""))))
                .andExpect(status().isForbidden());
        unchanged();
    }
}
