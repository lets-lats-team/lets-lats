package com.latser;

import com.latser.auth.LoginUser;
import com.latser.auth.Role;
import com.latser.common.Skeleton;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.context.annotation.Import;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.ResultActions;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;

import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import software.amazon.awssdk.core.sync.RequestBody;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.hamcrest.Matchers.contains;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.authentication;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/** 출력 요청 검사(A06, T13)와 LATS 검증 기록(A07, A08, T17). 워커가 할 일은 SQL로 대신한다 */
@SpringBootTest
@AutoConfigureMockMvc
@Import(TestcontainersConfiguration.class)
class ExportTest {

    static final JsonMapper JSON = JsonMapper.builder().build();
    static final String SHA = "ab".repeat(32);
    /** 실외기 → 분기 → (실내기 2, 실내기 1). 값은 모두 도면 판독값이라 확정값과 다르다 */
    static final String GRAPH = """
            {"system_name": "ODU-1", "outdoor": {"targetKey": "odu", "model": "AM080"}, "nodes": [], "pipes": [],
             "root": {"type": "BRANCH", "targetKey": "branch-1", "segmentKey": "seg-1", "height_diff_m": -1.0,
               "pipe": {"real_m": 1.0, "elbows": 0, "liquid_mm": 1.0, "gas_mm": 2.0}, "children": [
                 {"type": "INDOOR", "targetKey": "idu-2", "segmentKey": "seg-3", "model": "AM072", "height_diff_m": -1.0,
                  "pipe": {"real_m": 1.0, "elbows": 0, "liquid_mm": 1.0, "gas_mm": 2.0}},
                 {"type": "INDOOR", "targetKey": "idu-1", "segmentKey": "seg-2", "model": "AM072", "height_diff_m": -1.0,
                  "pipe": {"real_m": 1.0, "elbows": 0, "liquid_mm": 1.0, "gas_mm": 2.0}}]}}""";

    @Autowired
    MockMvc mvc;

    @Autowired
    JdbcTemplate jdbc;

    @Autowired
    PlatformTransactionManager transactions;

    @Value("${s3.public-endpoint}")
    String s3Endpoint;

    UUID analysis;
    UUID system;

    /** 검토 버전 3이고 SHD 필수 항목을 모두 확정한 계통 */
    @BeforeEach
    void confirmedSystem() {
        UUID project = UUID.randomUUID();
        UUID drawing = UUID.randomUUID();
        analysis = UUID.randomUUID();
        jdbc.update("INSERT INTO project (id, owner_id, name) VALUES (?, ?, '출력 시험')", project, Skeleton.SEED_USER);
        jdbc.update("""
                INSERT INTO document (id, project_id, role, object_key, file_name, file_size, request_id, request_hash)
                VALUES (?, ?, 'DRAWING', ?, 'a.dxf', 10, ?, 'h')""", drawing, project, "k/" + drawing, UUID.randomUUID());
        jdbc.update("""
                INSERT INTO analysis (id, project_id, drawing_id, input_json, request_id, request_hash, state, review_version)
                VALUES (?, ?, ?, '{}', ?, 'h', 'REVIEW', 3)""", analysis, project, drawing, UUID.randomUUID());
        system = system("ODU-1", GRAPH);
        equipment("odu", "OUTDOOR_UNIT", "RPUW082X9V");
        equipment("idu-1", "INDOOR_UNIT", "RNW072PA2S");
        equipment("idu-2", "INDOOR_UNIT", "RNW100PA2S");
        segment(1, "10.5", 3, "-6.1");
        segment(2, "2.5", 1, "0.4");
        segment(3, "3.25", 2, "-0.2");
        // 액관과 가스관이 모두 확정된 구간만 관경을 쓴다
        item("seg-1:diameter", false, "CONFIRMED", "{\"valueType\": \"SEGMENT_DIAMETER\", \"liquidMm\": 9.52, \"gasMm\": 19.05}");
        item("seg-2:diameter", false, "CONFIRMED", "{\"valueType\": \"SEGMENT_DIAMETER\", \"liquidMm\": 6.35, \"gasMm\": null}");
        item("seg-3:diameter", false, "PENDING", null);
        item("unit", true, "CONFIRMED", "{\"valueType\": \"DRAWING_UNIT\", \"unit\": \"MM\", \"scale\": null}");
    }

    @Test
    void unresolvedDocumentComparisonsDoNotBlockExport() throws Exception {
        for (String status : List.of("PENDING", "HELD")) {
            jdbc.update("""
                    INSERT INTO review_item (id, analysis_id, target_key, kind, status, original_json)
                    VALUES (?, ?, ?, 'COMPARISON', ?, '{"valueType":"COMPARISON"}'::jsonb)""",
                    UUID.randomUUID(), analysis, "compare:" + status, status);
        }

        export().andExpect(status().isAccepted());
    }

    private UUID system(String key, String graph) {
        UUID id = UUID.randomUUID();
        jdbc.update("INSERT INTO system_graph (id, analysis_id, system_key, graph_json) VALUES (?, ?, ?, ?::jsonb)", id, analysis, key, graph);
        return id;
    }

    private void item(String target, boolean required, String status, String adopted) {
        jdbc.update("""
                INSERT INTO review_item (id, analysis_id, system_graph_id, target_key, kind, status, original_json, adopted_json, shd_required)
                VALUES (?, ?, ?, ?, 'CAD_VALUE', ?, '{}', ?::jsonb, ?)""",
                UUID.randomUUID(), analysis, system, "ODU-1:" + target, status, adopted, required);
    }

    private static String model(String kind, String model) {
        return "{\"valueType\": \"EQUIPMENT\", \"elementKind\": \"%s\", \"tag\": null, \"model\": \"%s\", \"capacityKw\": null}".formatted(kind, model);
    }

    private void equipment(String target, String kind, String model) {
        item(target, true, "CONFIRMED", model(kind, model));
    }

    private void segment(int no, String lengthM, int elbows, String heightDiffM) {
        item("seg-" + no + ":length", true, "CONFIRMED", """
                {"valueType": "SEGMENT_LENGTH", "lengthKind": "PLANAR", "lengthM": %s, "elbowCount": %d}""".formatted(lengthM, elbows));
        item("seg-" + no + ":height", true, "CONFIRMED", "{\"valueType\": \"SEGMENT_HEIGHT\", \"heightDiffM\": %s}".formatted(heightDiffM));
    }

    private ResultActions export(String systemKey, int version, UUID requestId) throws Exception {
        return mvc.perform(post("/api/analyses/" + analysis + "/exports").contentType(MediaType.APPLICATION_JSON).content("""
                {"format": "SHD", "systemKey": "%s", "reviewVersion": %d, "targetVersion": "1.9.14.0", "requestId": "%s"}"""
                .formatted(systemKey, version, requestId)));
    }

    private ResultActions export() throws Exception {
        return export("ODU-1", 3, UUID.randomUUID());
    }

    private String exportId(ResultActions result) throws Exception {
        return JSON.readTree(result.andReturn().getResponse().getContentAsString()).get("exportId").asString();
    }

    private void blocked(ResultActions result, int status, String code) throws Exception {
        result.andExpect(status().is(status)).andExpect(jsonPath("$.code").value(code));
        assertThat(jdbc.queryForObject("SELECT count(*) FROM export_run WHERE analysis_id = ?", Integer.class, analysis)).isZero();
    }

    @Test
    void snapshotHasConfirmedValues() throws Exception {
        String id = exportId(export().andExpect(status().isAccepted()).andExpect(jsonPath("$.state").value("QUEUED")));

        JsonNode snapshot = JSON.readTree(jdbc.queryForObject("SELECT snapshot_json FROM export_run WHERE id = ?", String.class, UUID.fromString(id)));
        // 높이는 실외기부터 더한다: -6.1, -6.1 - 0.2, -6.1 + 0.4
        assertThat(snapshot).isEqualTo(JSON.readTree("""
                {"system_name": "ODU-1", "outdoor": {"model": "RPUW082X9V"},
                 "root": {"type": "BRANCH", "targetKey": "branch-1", "segmentKey": "seg-1", "height_diff_m": -6.1,
                   "pipe": {"real_m": 10.5, "elbows": 3, "liquid_mm": 9.52, "gas_mm": 19.05}, "children": [
                     {"type": "INDOOR", "targetKey": "idu-2", "segmentKey": "seg-3", "model": "RNW100PA2S", "height_diff_m": -6.3,
                      "pipe": {"real_m": 3.25, "elbows": 2, "liquid_mm": null, "gas_mm": null}},
                     {"type": "INDOOR", "targetKey": "idu-1", "segmentKey": "seg-2", "model": "RNW072PA2S", "height_diff_m": -5.7,
                      "pipe": {"real_m": 2.5, "elbows": 1, "liquid_mm": null, "gas_mm": null}}]}}"""));
    }

    @Test
    void heightAloneBlocksExport() throws Exception {
        jdbc.update("""
                UPDATE review_item SET status = 'HELD', hold_code = 'USER_HELD', adopted_json = NULL
                WHERE analysis_id = ? AND target_key = 'ODU-1:seg-2:height'""", analysis);
        ResultActions result = export();
        blocked(result, 422, "SHD_REQUIRED_UNCONFIRMED");
        result.andExpect(jsonPath("$.items[*].targetKey", contains("ODU-1:seg-2:height")));
    }

    @ParameterizedTest
    @CsvSource({"6.1,0", "10.1,4", "0.4,-5.7"})
    void indoorHeightsAccumulateIndependently(double delta, double expected) throws Exception {
        jdbc.update("""
                UPDATE review_item SET adopted_json = jsonb_set(adopted_json, '{heightDiffM}', to_jsonb(?::numeric))
                WHERE analysis_id = ? AND target_key = 'ODU-1:seg-2:height'""", delta, analysis);
        String id = exportId(export().andExpect(status().isAccepted()));
        JsonNode children = JSON.readTree(jdbc.queryForObject("SELECT snapshot_json FROM export_run WHERE id = ?",
                String.class, UUID.fromString(id))).path("root").path("children");
        assertThat(children.get(0).path("height_diff_m").asDouble()).isEqualTo(-6.3);
        assertThat(children.get(1).get("height_diff_m").asDouble()).isEqualTo(expected);
    }

    @Test
    void unconfirmedRequiredItemsAreListed() throws Exception {
        jdbc.update("UPDATE review_item SET status = 'HELD', hold_code = 'USER_HELD' WHERE analysis_id = ? AND target_key = 'ODU-1:seg-2:length'", analysis);
        item("seg-10:length", true, "PENDING", null);
        // 다른 계통의 미확정 항목은 이 계통의 출력을 막지 않는다
        jdbc.update("""
                INSERT INTO review_item (id, analysis_id, system_graph_id, target_key, kind, status, original_json, shd_required)
                VALUES (?, ?, ?, 'ODU-2:odu', 'CAD_VALUE', 'PENDING', '{}', true)""", UUID.randomUUID(), analysis, system("ODU-2", GRAPH));

        ResultActions result = export();
        blocked(result, 422, "SHD_REQUIRED_UNCONFIRMED");
        result.andExpect(jsonPath("$.items[*].targetKey", contains("ODU-1:seg-2:length", "ODU-1:seg-10:length")))
                .andExpect(jsonPath("$.items[0].status").value("HELD"))
                .andExpect(jsonPath("$.items[0].holdCode").value("USER_HELD"))
                .andExpect(jsonPath("$.items[0].kind").value("CAD_VALUE"))
                .andExpect(jsonPath("$.items[0].itemId").isNotEmpty());
    }

    /** A05가 이런 확정을 막지만 이미 확정되어 있어도 출력하지 않는다 */
    @Test
    void systemNotTracedToOutdoorIsBlocked() throws Exception {
        jdbc.update("UPDATE system_graph SET graph_json = graph_json - 'root' WHERE id = ?", system);
        jdbc.update("DELETE FROM review_item WHERE analysis_id = ? AND target_key <> 'ODU-1:odu'", analysis);

        ResultActions result = export();
        blocked(result, 422, "SHD_REQUIRED_UNCONFIRMED");
        result.andExpect(jsonPath("$.items[*].targetKey", contains("ODU-1:odu")));
    }

    /** 목록 밖 모델, 다른 계열, 실외기 모델을 실내기에 채택, 실내기 모델을 실외기에 채택, 목록에는 있으나 LATS에서 확인하지 않은 국내 모델 */
    @ParameterizedTest
    @CsvSource({"idu-1,INDOOR_UNIT,AM072JNGDBH1", "odu,OUTDOOR_UNIT,ARUM140LTE5", "idu-1,INDOOR_UNIT,RPUW082X9V", "odu,OUTDOOR_UNIT,RNW072PA2S",
            "idu-1,INDOOR_UNIT,RNJ0121K2UP", "odu,OUTDOOR_UNIT,RP-W321X9H"})
    void modelOutsideCatalogIsBlocked(String target, String kind, String model) throws Exception {
        jdbc.update("UPDATE review_item SET adopted_json = ?::jsonb WHERE analysis_id = ? AND target_key = ?", model(kind, model), analysis, "ODU-1:" + target);

        ResultActions result = export();
        blocked(result, 422, "SHD_MODEL_UNSUPPORTED");
        result.andExpect(jsonPath("$.items[*].targetKey", contains("ODU-1:" + target)));
    }

    private ResultActions draft(UUID requestId) throws Exception {
        return mvc.perform(post("/api/analyses/" + analysis + "/exports").contentType(MediaType.APPLICATION_JSON).content("""
                {"format":"SHD","systemKey":"ODU-1","reviewVersion":3,"targetVersion":"1.9.14.0",
                 "draftAcknowledged":true,"requestId":"%s"}""".formatted(requestId)));
    }

    @Test
    void draftRequiresConsentAndKeepsItsIdentity() throws Exception {
        jdbc.update("UPDATE review_item SET adopted_json = ?::jsonb WHERE analysis_id = ? AND target_key = ?",
                model("INDOOR_UNIT", "RNW1101A2S"), analysis, "ODU-1:idu-1");
        UUID key = UUID.randomUUID();
        blocked(export("ODU-1", 3, key), 422, "SHD_DRAFT_CONFIRMATION_REQUIRED");
        String id = exportId(draft(key).andExpect(status().isAccepted()));
        assertThat(exportId(draft(key))).isEqualTo(id);
        export("ODU-1", 3, key).andExpect(status().isConflict()).andExpect(jsonPath("$.code").value("IDEMPOTENCY_CONFLICT"));
        mvc.perform(get("/api/exports/" + id)).andExpect(jsonPath("$.draft").value(true));
        jdbc.update("UPDATE export_run SET state='READY', object_key='draft.shd', checksum_sha256=? WHERE id=?",
                "e".repeat(64), UUID.fromString(id));
        mvc.perform(get("/api/exports/" + id)).andExpect(jsonPath("$.fileName").value("ODU-1_v3_draft.shd"));
    }

    @Test
    void acknowledgementNeverAllowsUnknownOrUntestedModels() throws Exception {
        jdbc.update("UPDATE review_item SET adopted_json = ?::jsonb WHERE analysis_id = ? AND target_key = ?",
                model("INDOOR_UNIT", "RNW1101A2S"), analysis, "ODU-1:idu-1");
        for (String name : new String[]{"RP-W321X9H", "UNKNOWN", "RNW1101A2S"}) {
            jdbc.update("UPDATE review_item SET adopted_json = ?::jsonb WHERE analysis_id = ? AND target_key = ?",
                    model("OUTDOOR_UNIT", name), analysis, "ODU-1:odu");
            blocked(draft(UUID.randomUUID()), 422, "SHD_MODEL_UNSUPPORTED");
        }
    }

    @Test
    void draftIndoorAndOutdoorAreBothListed() throws Exception {
        jdbc.update("UPDATE review_item SET adopted_json = ?::jsonb WHERE analysis_id = ? AND target_key = ?", model("INDOOR_UNIT", "RNW0401A2S"), analysis, "ODU-1:idu-1");
        jdbc.update("UPDATE review_item SET adopted_json = ?::jsonb WHERE analysis_id = ? AND target_key = ?", model("OUTDOOR_UNIT", "RPUW181X9H"), analysis, "ODU-1:odu");

        ResultActions result = export();
        blocked(result, 422, "SHD_DRAFT_CONFIRMATION_REQUIRED");
        result.andExpect(jsonPath("$.items[*].targetKey", contains("ODU-1:idu-1", "ODU-1:odu")));
    }

    /** 확인한 기존 모델(정리본 실내기와 확인한 종류의 실외기)만 있으면 통과한다 */
    @Test
    void verifiedExistingModelsAreAccepted() throws Exception {
        jdbc.update("UPDATE review_item SET adopted_json = ?::jsonb WHERE analysis_id = ? AND target_key = ?", model("INDOOR_UNIT", "RNW020PC2S"), analysis, "ODU-1:idu-1");
        jdbc.update("UPDATE review_item SET adopted_json = ?::jsonb WHERE analysis_id = ? AND target_key = ?", model("OUTDOOR_UNIT", "RP-W222X9T"), analysis, "ODU-1:odu");

        export().andExpect(status().isAccepted());
    }

    /** 열어 본 시리즈(SUPER 5)의 여러 모듈 실외기는 받는다 */
    @Test
    void superFiveOutdoorIsAccepted() throws Exception {
        jdbc.update("UPDATE review_item SET adopted_json = ?::jsonb WHERE analysis_id = ? AND target_key = ?",
                model("OUTDOOR_UNIT", "RP-W26FX9V"), analysis, "ODU-1:odu");

        export().andExpect(status().isAccepted());
    }

    @Test
    void staleVersionUnknownSystemAndUnreadyAnalysisAreBlocked() throws Exception {
        ResultActions stale = export("ODU-1", 2, UUID.randomUUID());
        blocked(stale, 409, "REVIEW_VERSION_CONFLICT");
        stale.andExpect(jsonPath("$.currentReviewVersion").value(3));
        blocked(export("ODU-9", 3, UUID.randomUUID()), 404, "NOT_FOUND");

        // 계통 판독 전에 만든 분석의 고정 계통은 확정할 항목이 없다
        system("SKELETON-1", GRAPH);
        blocked(export("SKELETON-1", 3, UUID.randomUUID()), 409, "ANALYSIS_NOT_READY");

        jdbc.update("UPDATE analysis SET stage = 'LAYER_ROLES' WHERE id = ?", analysis);
        blocked(export(), 409, "ANALYSIS_NOT_READY");
        jdbc.update("UPDATE analysis SET stage = NULL, state = 'RUNNING' WHERE id = ?", analysis);
        ResultActions running = export();
        blocked(running, 409, "ANALYSIS_NOT_READY");
        running.andExpect(jsonPath("$.currentState").value("RUNNING"));
    }

    @Test
    void otherLatsVersionIsBlocked() throws Exception {
        ResultActions result = mvc.perform(post("/api/analyses/" + analysis + "/exports").contentType(MediaType.APPLICATION_JSON).content("""
                {"format": "SHD", "systemKey": "ODU-1", "reviewVersion": 3, "targetVersion": "1.9.14.O", "requestId": "%s"}"""
                .formatted(UUID.randomUUID())));
        blocked(result, 400, "VALIDATION_FAILED");
        result.andExpect(jsonPath("$.errors[0].field").value("targetVersion"));
    }

    @Test
    void resentRequestGetsSameExportEvenAfterReviewChanged() throws Exception {
        UUID requestId = UUID.randomUUID();
        String first = exportId(export("ODU-1", 3, requestId).andExpect(status().isAccepted()));
        jdbc.update("UPDATE analysis SET review_version = 4 WHERE id = ?", analysis);

        assertThat(exportId(export("ODU-1", 3, requestId).andExpect(status().isAccepted()))).isEqualTo(first);
        export("ODU-1", 4, requestId).andExpect(status().isConflict()).andExpect(jsonPath("$.code").value("IDEMPOTENCY_CONFLICT"));
    }

    @Test
    void sameRequestAtOnceMakesOneExport() throws Exception {
        UUID requestId = UUID.randomUUID();
        CountDownLatch start = new CountDownLatch(1);
        ExecutorService pool = Executors.newFixedThreadPool(4);
        try {
            List<Future<String>> calls = new ArrayList<>();
            for (int i = 0; i < 4; i++) {
                calls.add(pool.submit(() -> {
                    start.await();
                    return exportId(export("ODU-1", 3, requestId).andExpect(status().isAccepted()));
                }));
            }
            start.countDown();
            Set<String> ids = new HashSet<>();
            for (Future<String> call : calls) {
                ids.add(call.get());
            }
            assertThat(ids).hasSize(1);
        } finally {
            pool.shutdownNow();
        }
    }

    /** 검토 저장(A05)이 끝나기를 기다렸다가 새 버전으로 판정한다 */
    @Test
    void waitsForReviewBeingSaved() throws Exception {
        ExecutorService pool = Executors.newSingleThreadExecutor();
        try {
            Future<ResultActions> call = new TransactionTemplate(transactions).execute(tx -> {
                jdbc.update("UPDATE analysis SET review_version = 4 WHERE id = ?", analysis);
                Future<ResultActions> waiting = pool.submit(() -> export());
                assertThatThrownBy(() -> waiting.get(1, TimeUnit.SECONDS)).isInstanceOf(TimeoutException.class);
                return waiting;
            });
            blocked(call.get(), 409, "REVIEW_VERSION_CONFLICT");
        } finally {
            pool.shutdownNow();
        }
    }

    @Test
    void comparisonUsesOnlyTheReadyExportSnapshot() throws Exception {
        String graph = GRAPH.replace("\"type\": \"BRANCH\"", """
                "type":"BRANCH","drawing":{"branchModel":"PBL-3501H2","branchSource":"ATTRIBUTE",
                "liquidMm":6.35,"liquidSource":"LEGEND","privateNote":"never send"}""");
        jdbc.update("UPDATE system_graph SET graph_json = ?::jsonb WHERE id = ?", graph, system);
        String id = readyExport();
        jdbc.update("UPDATE system_graph SET graph_json = ?::jsonb WHERE id = ?", GRAPH, system);
        String url = "/api/exports/" + id + "/comparison";
        mvc.perform(get(url)).andExpect(status().isOk())
                .andExpect(jsonPath("$.exportId").value(id))
                .andExpect(jsonPath("$.segments[0].branchModel").value("PBL-3501H2"))
                .andExpect(jsonPath("$.segments[0].drawingLiquidMm").value(6.35))
                .andExpect(jsonPath("$.segments[0].confirmedLiquidMm").value(9.52))
                .andExpect(jsonPath("$.segments[0].privateNote").doesNotExist())
                .andExpect(jsonPath("$.segments[1].indoorModel").value("RNW100PA2S"))
                .andExpect(jsonPath("$.segments[1].tag").value("1"))
                .andExpect(jsonPath("$.segments[2].path").value("01"));
        jdbc.update("DELETE FROM export_run WHERE id = ?", UUID.fromString(id));
        mvc.perform(get(url)).andExpect(status().isNotFound());
        String queued = exportId(export());
        mvc.perform(get("/api/exports/" + queued + "/comparison")).andExpect(status().isNotFound());
    }

    private String readyExport() throws Exception {
        String id = exportId(export());
        jdbc.update("UPDATE export_run SET state = 'READY', object_key = ?, checksum_sha256 = ? WHERE id = ?", "exports/" + id + ".shd", SHA, UUID.fromString(id));
        return id;
    }

    @Test
    void readyExportGivesSignedDownload() throws Exception {
        String queued = exportId(export());
        mvc.perform(get("/api/exports/" + queued)).andExpect(status().isOk())
                .andExpect(jsonPath("$.exportId").value(queued))
                .andExpect(jsonPath("$.analysisId").value(analysis.toString()))
                .andExpect(jsonPath("$.format").value("SHD"))
                .andExpect(jsonPath("$.state").value("QUEUED"))
                .andExpect(jsonPath("$.systemKey").value("ODU-1"))
                .andExpect(jsonPath("$.reviewVersion").value(3))
                .andExpect(jsonPath("$.targetVersion").value("1.9.14.0"))
                .andExpect(jsonPath("$.downloadUrl").doesNotExist())
                .andExpect(jsonPath("$.createdAt").isNotEmpty());

        String id = readyExport();
        JsonNode ready = JSON.readTree(mvc.perform(get("/api/exports/" + id))
                .andExpect(jsonPath("$.state").value("READY"))
                .andExpect(jsonPath("$.fileName").value("ODU-1_v3.shd"))
                .andExpect(jsonPath("$.sha256").value(SHA))
                .andExpect(jsonPath("$.downloadExpiresAt").isNotEmpty()).andReturn().getResponse().getContentAsString());
        assertThat(ready.get("downloadUrl").asString()).startsWith(s3Endpoint + "/latser-test/exports/" + id + ".shd?")
                .contains("response-content-disposition=attachment", "X-Amz-Signature=");
    }

    private LoginUser verifier() {
        UUID id = UUID.randomUUID();
        jdbc.update("INSERT INTO app_user (id, auth_subject, role, display_name) VALUES (?, ?, 'VERIFIER', '검증 담당 A')", id, "t" + id);
        return new LoginUser(id, "t" + id, "검증 담당 A", Role.VERIFIER);
    }

    @Test
    void confirmsOnlyOwnedReadyFileWithReceiptAndMatchingChecksum() throws Exception {
        String id = readyExport();
        String file = "/api/exports/" + id + "/file";
        String confirmation = "/api/exports/" + id + "/download-confirmation";
        String fakeReceipt = UUID.randomUUID().toString();
        mvc.perform(get(file)).andExpect(status().isNotFound());
        mvc.perform(post(confirmation).contentType(MediaType.APPLICATION_JSON)
                .content(downloadConfirmation(SHA, fakeReceipt))).andExpect(status().isBadRequest());
        mvc.perform(get("/api/exports/" + id)).andExpect(jsonPath("$.downloadedAt").doesNotExist());
        byte[] bytes = {1, 2, 3};
        try (var s3 = TestcontainersConfiguration.s3Client(s3Endpoint)) {
            s3.putObject(b -> b.bucket(TestcontainersConfiguration.BUCKET).key("exports/" + id + ".shd"), RequestBody.fromBytes(bytes));
        }
        mvc.perform(get(file)).andExpect(status().isServiceUnavailable());
        assertThat(jdbc.queryForObject("SELECT download_receipt FROM export_run WHERE id = ?", UUID.class, UUID.fromString(id))).isNull();
        String actualSha = Skeleton.sha256Hex(bytes);
        jdbc.update("UPDATE export_run SET checksum_sha256 = ? WHERE id = ?", actualSha, UUID.fromString(id));
        LoginUser verifier = verifier();
        mvc.perform(get(file).with(authentication(verifier.authentication()))).andExpect(status().isForbidden());
        String receipt = mvc.perform(get(file)).andExpect(status().isOk()).andExpect(content().bytes(bytes))
                .andReturn().getResponse().getHeader("X-Download-Receipt");
        assertThat(receipt).isNotBlank();
        mvc.perform(post(confirmation).with(authentication(verifier.authentication())).contentType(MediaType.APPLICATION_JSON)
                .content(downloadConfirmation(actualSha, receipt))).andExpect(status().isForbidden());
        mvc.perform(post(confirmation).contentType(MediaType.APPLICATION_JSON)
                .content(downloadConfirmation("cd".repeat(32), receipt))).andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.code").value("CHECKSUM_MISMATCH"));
        mvc.perform(get("/api/exports/" + id)).andExpect(jsonPath("$.downloadedAt").doesNotExist());
        mvc.perform(post(confirmation).contentType(MediaType.APPLICATION_JSON)
                .content(downloadConfirmation(actualSha, receipt))).andExpect(status().isNoContent());
        String first = JSON.readTree(mvc.perform(get("/api/exports/" + id)).andReturn().getResponse().getContentAsString())
                .get("downloadedAt").asString();
        assertThat(first).isNotBlank();
        mvc.perform(post(confirmation).contentType(MediaType.APPLICATION_JSON)
                .content(downloadConfirmation(actualSha, receipt))).andExpect(status().isNoContent());
        mvc.perform(get("/api/exports/" + id)).andExpect(jsonPath("$.downloadedAt").value(first));
        String queued = exportId(export());
        mvc.perform(post("/api/exports/" + queued + "/download-confirmation").contentType(MediaType.APPLICATION_JSON)
                .content(downloadConfirmation(SHA, receipt))).andExpect(status().isConflict());
    }

    private static String downloadConfirmation(String sha, String receipt) {
        return "{\"sha256\":\"%s\",\"receipt\":\"%s\"}".formatted(sha, receipt);
    }

    private static final String PASSED = checks("PASS", "PASS", "PASS", "PASS");

    private static String checks(String shdImport, String valueMatch, String hvcReopen, String systemCheck) {
        return """
                {"shdImport": {"result": "%s"}, "valueMatch": {"result": "%s"}, "hvcReopen": {"result": "%s"},
                 "systemCheck": {"result": "%s", "note": "경고 0건"}}""".formatted(shdImport, valueMatch, hvcReopen, systemCheck);
    }

    private ResultActions check(LoginUser user, String exportId, String version, String sha, String result, String checks) throws Exception {
        return mvc.perform(post("/api/exports/" + exportId + "/lats-checks").with(authentication(user.authentication()))
                .contentType(MediaType.APPLICATION_JSON).content("""
                        {"appVersion": "%s", "sha256": "%s", "result": "%s", "checks": %s}""".formatted(version, sha, result, checks)));
    }

    @Test
    void verifierRecordsLatsCheck() throws Exception {
        LoginUser verifier = verifier();
        String id = readyExport();
        mvc.perform(get("/api/exports/" + id)).andExpect(jsonPath("$.latsChecks").isEmpty());
        check(verifier, id, "1.9.14.0", SHA, "FAIL", checks("FAIL", "SKIPPED", "SKIPPED", "SKIPPED")).andExpect(status().isCreated());
        // Windows Get-FileHash는 대문자를 낸다
        check(verifier, id, "1.9.14.0", SHA.toUpperCase(), "PASS", PASSED)
                .andExpect(status().isCreated()).andExpect(jsonPath("$.latsCheckId").isNotEmpty());

        mvc.perform(get("/api/exports/" + id))
                .andExpect(jsonPath("$.latsChecks[*].result", contains("PASS", "FAIL")))
                .andExpect(jsonPath("$.latsChecks[0].checkedBy.userId").value(verifier.id().toString()))
                .andExpect(jsonPath("$.latsChecks[0].checkedBy.displayName").value("검증 담당 A"))
                .andExpect(jsonPath("$.latsChecks[0].appVersion").value("1.9.14.0"))
                .andExpect(jsonPath("$.latsChecks[0].sha256").value(SHA))
                .andExpect(jsonPath("$.latsChecks[0].checks.systemCheck.note").value("경고 0건"))
                .andExpect(jsonPath("$.latsChecks[0].checks.extra").isMap())
                .andExpect(jsonPath("$.latsChecks[0].checkedAt").isNotEmpty())
                .andExpect(jsonPath("$.latsChecks[1].checks.shdImport.result").value("FAIL"));

        // 상태를 읽은 직후 검증 기록이 생겨도 READY가 아닌 응답에는 넣지 않는다
        jdbc.update("UPDATE export_run SET state = 'RUNNING' WHERE id = ?", UUID.fromString(id));
        mvc.perform(get("/api/exports/" + id)).andExpect(jsonPath("$.state").value("RUNNING")).andExpect(jsonPath("$.latsChecks").isEmpty());
    }

    @Test
    void latsCheckOfAnotherFileOrVersionIsRefused() throws Exception {
        LoginUser verifier = verifier();
        String id = readyExport();
        check(verifier, id, "1.9.14.0", "cd".repeat(32), "PASS", PASSED)
                .andExpect(status().isBadRequest()).andExpect(jsonPath("$.code").value("CHECKSUM_MISMATCH"));
        check(verifier, id, "1.9.13.23", SHA, "PASS", PASSED).andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.code").value("TARGET_VERSION_MISMATCH")).andExpect(jsonPath("$.expectedVersion").value("1.9.14.0"));
        // 전체 결과와 단계별 결과가 맞지 않는다
        check(verifier, id, "1.9.14.0", SHA, "PASS", checks("PASS", "PASS", "SKIPPED", "PASS"))
                .andExpect(status().isBadRequest()).andExpect(jsonPath("$.errors[0].field").value("result"));
        check(verifier, id, "1.9.14.0", SHA, "FAIL", PASSED)
                .andExpect(status().isBadRequest()).andExpect(jsonPath("$.errors[0].field").value("result"));
        check(verifier, id, "1.9.14.0", SHA, "FAIL", checks("PASS", "PASS", "PASS", "FAIL").replace("경고 0건", " "))
                .andExpect(status().isBadRequest()).andExpect(jsonPath("$.errors[0].field").value("checks.systemCheck.note"));
        check(verifier, id, "1.9.14.0", SHA, "PASS", "{\"shdImport\": {\"result\": \"PASS\"}}").andExpect(status().isBadRequest());
        check(verifier, UUID.randomUUID().toString(), "1.9.14.0", SHA, "PASS", PASSED).andExpect(status().isNotFound());
        // 출력 소유자라도 검증 담당이 아니면 기록하지 못한다
        check(TestcontainersConfiguration.SEED_LOGIN, id, "1.9.14.0", SHA, "PASS", PASSED).andExpect(status().isForbidden());

        String queued = exportId(export());
        check(verifier, queued, "1.9.14.0", SHA, "PASS", PASSED).andExpect(status().isConflict())
                .andExpect(jsonPath("$.code").value("EXPORT_NOT_CHECKABLE")).andExpect(jsonPath("$.currentState").value("QUEUED"));
        UUID csv = UUID.randomUUID();
        jdbc.update("""
                INSERT INTO export_run (id, analysis_id, system_graph_id, review_version, request_id, request_hash, format, state, snapshot_json, object_key, checksum_sha256)
                VALUES (?, ?, ?, 3, ?, 'h', 'CSV', 'READY', '{}', ?, ?)""", csv, analysis, system, UUID.randomUUID(), "exports/" + csv, SHA);
        check(verifier, csv.toString(), "1.9.14.0", SHA, "PASS", PASSED).andExpect(status().isConflict());
        assertThat(jdbc.queryForObject("SELECT count(*) FROM lats_check WHERE export_id IN (?, ?, ?)", Integer.class,
                UUID.fromString(id), UUID.fromString(queued), csv)).isZero();
    }
}
