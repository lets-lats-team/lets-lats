package com.latser;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.anonymous;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.authentication;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Base64;
import java.util.Comparator;
import java.util.List;
import java.util.UUID;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.context.annotation.Import;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder;

import com.latser.auth.LoginUser;
import com.latser.auth.Role;

import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;

/** A10 내 프로젝트 목록과 A11 프로젝트 상세. 시험마다 새 사용자를 만들어 다른 시험의 프로젝트와 섞이지 않게 한다. */
@SpringBootTest
@AutoConfigureMockMvc
@Import(TestcontainersConfiguration.class)
class ProjectListTest {

    static final Instant T0 = Instant.parse("2026-12-01T00:00:00.123456Z");

    @Autowired
    MockMvc mvc;

    @Autowired
    JdbcTemplate jdbc;

    @Autowired
    JsonMapper json;

    // A10

    @Test
    void listsOnlyMyProjectsNewestFirstWithLatestAnalysis() throws Exception {
        LoginUser me = user(Role.USER);
        LoginUser stranger = user(Role.USER);
        UUID old = project(me, "오래된 작업", T0);
        UUID recent = project(me, "최근 작업", T0.plusSeconds(60));
        project(stranger, "남의 작업", T0.plusSeconds(120));
        UUID doc = document(old, T0, "{}");
        analysis(old, doc, "FAILED", T0.plusSeconds(1));
        UUID latest = analysis(old, doc, "REVIEW", T0.plusSeconds(2));
        UUID nextDrawing = document(old, T0.plusSeconds(3), "{}");
        jdbc.update("UPDATE document SET file_name = 'b.dxf', revision_label = 'R2' WHERE id = ?", nextDrawing);
        UUID optional = document(old, T0.plusSeconds(4), "{}");
        jdbc.update("UPDATE document SET role = 'BOQ' WHERE id = ?", optional);

        JsonNode page = list(me, "");
        assertThat(ids(page)).containsExactly(recent.toString(), old.toString());
        assertThat(page.get("nextCursor").isNull()).isTrue();
        JsonNode first = page.get("items").get(0);
        assertThat(first.get("name").asString()).isEqualTo("최근 작업");
        assertThat(first.get("latestAnalysis").isNull()).isTrue();
        assertThat(first.get("latestDrawing").isNull()).isTrue();
        JsonNode drawing = page.get("items").get(1).get("latestDrawing");
        assertThat(drawing.get("documentId").asString()).isEqualTo(nextDrawing.toString());
        assertThat(drawing.get("fileName").asString()).isEqualTo("b.dxf");
        assertThat(drawing.get("revisionLabel").asString()).isEqualTo("R2");
        assertThat(drawing.get("fileSize").asLong()).isEqualTo(10);
        JsonNode second = page.get("items").get(1).get("latestAnalysis");
        assertThat(second.get("analysisId").asString()).isEqualTo(latest.toString());
        assertThat(second.get("state").asString()).isEqualTo("REVIEW");
        assertThat(second.get("stage").asString()).isEqualTo("LAYER_ROLES");
    }

    @Test
    void countsDownloadedCurrentShdOncePerSystemAndInvalidatesOlderWork() throws Exception {
        LoginUser me = user(Role.USER);
        UUID p = project(me, "출력 완료 시험", T0);
        UUID doc = document(p, T0, "{}");
        UUID a = analysis(p, doc, "REVIEW", T0.plusSeconds(1));
        jdbc.update("UPDATE analysis SET stage = NULL, review_version = 3 WHERE id = ?", a);
        assertThat(progress(me).get("targetSystems").asInt()).isZero();
        UUID first = graph(a, "SYS-1");
        UUID second = graph(a, "SYS-2");
        jdbc.update("UPDATE system_graph SET graph_json = '{\"root\":{}}' WHERE id IN (?, ?)", first, second);
        UUID pipe = graph(a, "PIPE-1");
        jdbc.update("UPDATE system_graph SET graph_json = '{\"holdReason\":\"NO_OUTDOOR\",\"candidates\":[],\"nodes\":[],\"terminals\":[]}' WHERE id = ?", pipe);
        UUID draft = export(a, first, "SHD", "READY", T0.plusSeconds(2));
        jdbc.update("UPDATE export_run SET snapshot_json = '{\"draftAcknowledged\":true}', downloaded_at = now() WHERE id = ?", draft);
        UUID duplicate = export(a, first, "SHD", "READY", T0.plusSeconds(3));
        UUID remaining = export(a, second, "SHD", "READY", T0.plusSeconds(4));
        assertProgress(me, 2, 2, 1, 1);
        jdbc.update("UPDATE export_run SET downloaded_at = now() WHERE id = ?", remaining);
        assertProgress(me, 2, 2, 2, 1);
        jdbc.update("UPDATE export_run SET downloaded_at = now() WHERE id = ?", duplicate);
        assertProgress(me, 2, 2, 2, 0);
        jdbc.update("UPDATE system_graph SET graph_json = '{}' WHERE id = ?", second);
        assertProgress(me, 2, 1, 1, 0);
        jdbc.update("UPDATE system_graph SET graph_json = '{\"root\":{}}' WHERE id = ?", second);
        assertThat(progress(me).get("excludedFragments").asInt()).isEqualTo(1);
        jdbc.update("UPDATE system_graph SET graph_json = '{\"holdReason\":\"NO_OUTDOOR\",\"candidates\":[{\"kind\":\"INDOOR\"}],\"nodes\":[]}' WHERE id = ?", pipe);
        assertProgress(me, 3, 2, 2, 0);
        jdbc.update("UPDATE system_graph SET graph_json = '{\"holdReason\":\"NO_OUTDOOR\",\"candidates\":[],\"nodes\":[],\"terminals\":[]}' WHERE id = ?", pipe);
        jdbc.update("UPDATE analysis SET review_version = 4 WHERE id = ?", a);
        revise(me, a, second, 4);
        assertProgress(me, 2, 1, 1, 0);
        jdbc.update("UPDATE analysis SET review_version = 5 WHERE id = ?", a);
        revise(me, a, first, 5);
        assertProgress(me, 2, 0, 0, 0);
        UUID latest = analysis(p, doc, "REVIEW", T0.plusSeconds(5));
        assertThat(progress(me).isNull()).isTrue();
        jdbc.update("UPDATE analysis SET stage = NULL WHERE id = ?", latest);
        assertProgress(me, 0, 0, 0, 0);
        document(p, T0.plusSeconds(6), "{}");
        assertThat(progress(me).isNull()).isTrue();
    }

    private void revise(LoginUser me, UUID analysis, UUID system, int revision) {
        UUID item = UUID.randomUUID();
        jdbc.update("""
                INSERT INTO review_item (id, analysis_id, system_graph_id, target_key, kind, status, original_json)
                VALUES (?, ?, ?, ?, 'CAD_VALUE', 'PENDING', '{}')""", item, analysis, system, "item:" + item);
        jdbc.update("""
                INSERT INTO review_revision (analysis_id, revision_no, item_id, changed_by, before_json, after_json, reason)
                VALUES (?, ?, ?, ?, '{}', '{}', '도면 확인')""", analysis, revision, item, me.id());
    }

    private JsonNode progress(LoginUser me) throws Exception {
        return list(me, "").get("items").get(0).get("shdProgress");
    }

    private void assertProgress(LoginUser me, int target, int ready, int downloaded, int draft) throws Exception {
        JsonNode progress = progress(me);
        assertThat(progress.get("targetSystems").asInt()).isEqualTo(target);
        assertThat(progress.get("readySystems").asInt()).isEqualTo(ready);
        assertThat(progress.get("downloadedSystems").asInt()).isEqualTo(downloaded);
        assertThat(progress.get("draftDownloadedSystems").asInt()).isEqualTo(draft);
    }

    @Test
    void latestDrawingWithoutAnalysisBreaksTiesByIdAndAllowsNullRevision() throws Exception {
        LoginUser me = user(Role.USER);
        UUID p = project(me, "판독 전 작업", T0);
        UUID first = document(p, T0, "{}");
        UUID second = document(p, T0, "{}");
        UUID expected = first.toString().compareTo(second.toString()) > 0 ? first : second;
        JsonNode item = list(me, "").get("items").get(0);
        assertThat(item.get("latestAnalysis").isNull()).isTrue();
        assertThat(item.get("latestDrawing").get("documentId").asString()).isEqualTo(expected.toString());
        assertThat(item.get("latestDrawing").get("revisionLabel").isNull()).isTrue();
    }

    @Test
    void verifierSeesOnlyOwnProjectsAndEmptyListIsEmpty() throws Exception {
        LoginUser verifier = user(Role.VERIFIER);
        project(user(Role.USER), "남의 작업", T0);
        JsonNode empty = list(verifier, "");
        assertThat(empty.get("items")).isEqualTo(json.createArrayNode());
        assertThat(empty.get("nextCursor").isNull()).isTrue();

        UUID mine = project(verifier, "검증 담당 작업", T0);
        assertThat(ids(list(verifier, ""))).containsExactly(mine.toString());
    }

    @ParameterizedTest
    @ValueSource(ints = {5, 4})
    void pagesWithTiesHaveNoGapsOrDuplicates(int count) throws Exception {
        LoginUser me = user(Role.USER);
        List<String> expected = new ArrayList<>();
        for (int i = 0; i < count; i++) {
            expected.add(project(me, "같은 시각 " + i, T0).toString());
        }
        // PostgreSQL uuid 순서는 소문자 16진 문자열 순서와 같다(Java UUID.compareTo와는 다르다)
        expected.sort(Comparator.reverseOrder());

        List<String> seen = new ArrayList<>();
        List<Integer> sizes = new ArrayList<>();
        String cursor = null;
        do {
            JsonNode page = list(me, cursor == null ? "limit=2" : "limit=2&cursor=" + cursor);
            sizes.add(page.get("items").size());
            seen.addAll(ids(page));
            cursor = page.get("nextCursor").isNull() ? null : page.get("nextCursor").asString();
        } while (cursor != null && sizes.size() < 10);

        assertThat(sizes).containsExactlyElementsOf(count == 5 ? List.of(2, 2, 1) : List.of(2, 2));
        assertThat(seen).containsExactlyElementsOf(expected);
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "",
            "!!not-base64!!",
            "bm90IGpzb24",                       // "not json"
            "WzFd",                              // [1]
            "eyJjcmVhdGVkQXQiOiIyMDI2LTExLTI2In0", // 계약 예시 {"createdAt":"2026-11-26"}: id 없음
            "eyJpZCI6IjBiN2MxZDJlLTNmNDAtNGE1MS04YjYyLTdjODNkOTRlNWY2MSJ9", // createdAt 없음
            "eyJjcmVhdGVkQXQiOiIyMDI2LTEyLTAxVDAwOjAwOjAwWiIsImlkIjpudWxsfQ", // id null
            "eyJjcmVhdGVkQXQiOiJ5ZXN0ZXJkYXkiLCJpZCI6IjBiN2MxZDJlLTNmNDAtNGE1MS04YjYyLTdjODNkOTRlNWY2MSJ9", // 시각 형식 틀림
            "eyJjcmVhdGVkQXQiOiIyMDI2LTEyLTAxVDAwOjAwOjAwWiIsImlkIjoiYWJjIn0" // UUID 아님
    })
    void badCursorIs400(String cursor) throws Exception {
        mvc.perform(get("/api/projects").param("cursor", cursor))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.code").value("VALIDATION_FAILED"))
                .andExpect(jsonPath("$.errors[0].field").value("cursor"));
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "{\"createdAt\":\"+1000000000-12-31T23:59:59Z\",\"id\":\"0b7c1d2e-3f40-4a51-8b62-7c83d94e5f61\"}", // DB 범위 밖 시각
            "{\"createdAt\":\"2026-12-01T00:00:00Z\",\"id\":\"1-1-1-1-1\"}"                              // 축약 UUID
    })
    void outOfRangeOrShortCursorFieldsAre400(String cursorJson) throws Exception {
        badCursorIs400(Base64.getUrlEncoder().withoutPadding().encodeToString(cursorJson.getBytes(StandardCharsets.UTF_8)));
    }

    @Test
    void paddedCursorIs400() throws Exception {
        StringBuilder text = new StringBuilder("{\"createdAt\":\"2026-12-01T00:00:00Z\",\"id\":\"0b7c1d2e-3f40-4a51-8b62-7c83d94e5f61\"}");
        while (text.length() % 3 == 0) {
            text.append(' ');   // 패딩(=)이 붙는 길이로 맞춘다
        }
        String padded = Base64.getUrlEncoder().encodeToString(text.toString().getBytes(StandardCharsets.UTF_8));
        assertThat(padded).endsWith("=");
        badCursorIs400(padded);
    }

    @ParameterizedTest
    @ValueSource(strings = {"0", "101"})
    void limitOutOfRangeIs400(String limit) throws Exception {
        mvc.perform(get("/api/projects").param("limit", limit)).andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.code").value("VALIDATION_FAILED"));
    }

    @Test
    void anonymousIs401() throws Exception {
        mvc.perform(get("/api/projects").with(anonymous())).andExpect(status().isUnauthorized());
        mvc.perform(get("/api/projects/" + UUID.randomUUID()).with(anonymous())).andExpect(status().isUnauthorized());
    }

    // A11

    @Test
    void detailHasDocumentsAnalysesExportsAndLatestCheck() throws Exception {
        LoginUser me = user(Role.USER);
        UUID p = project(me, "상세 작업", T0);
        UUID drawing = document(p, T0.plusSeconds(1), "{\"building\":\"교회동\",\"floors\":[\"1F\",\"2F\"]}");
        UUID boq = document(p, T0.plusSeconds(2), "{}");
        UUID older = analysis(p, drawing, "REVIEW", T0.plusSeconds(3));
        UUID newer = analysis(p, drawing, "FAILED", T0.plusSeconds(4));
        UUID graph = graph(older, "SKELETON-1");
        UUID firstExport = export(older, graph, "SHD", "READY", T0.plusSeconds(5));
        UUID secondExport = export(older, graph, "CSV", "QUEUED", T0.plusSeconds(6));
        check(firstExport, me, "PASS", T0.plusSeconds(7));
        check(firstExport, me, "FAIL", T0.plusSeconds(8));
        // 다른 분석의 출력이 섞이지 않는지 보려고 가장 최근 분석에도 출력 하나를 둔다
        UUID newest = analysis(p, boq, "REVIEW", T0.plusSeconds(9));
        UUID newestExport = export(newest, graph(newest, "SKELETON-2"), "PDF", "FAILED", T0.plusSeconds(4));

        JsonNode d = detail(me, p);
        assertThat(d.get("projectId").asString()).isEqualTo(p.toString());
        assertThat(d.get("aiEnabled").asBoolean()).isFalse();
        JsonNode docs = d.get("documents");
        assertThat(docs).hasSize(2);
        assertThat(docs.get(0).get("documentId").asString()).isEqualTo(drawing.toString());
        assertThat(docs.get(0).get("scope").get("building").asString()).isEqualTo("교회동");
        assertThat(docs.get(0).get("scope").get("floors").toString()).isEqualTo("[\"1F\",\"2F\"]");
        assertThat(docs.get(1).get("documentId").asString()).isEqualTo(boq.toString());
        assertThat(docs.get(1).get("scope").get("building").isNull()).isTrue();
        assertThat(docs.get(1).get("scope").get("floors").isNull()).isTrue();
        assertThat(docs.get(1).get("fileSize").asLong()).isEqualTo(10);

        JsonNode analyses = d.get("analyses");
        List<String> analysisIds = new ArrayList<>();
        List<List<String>> exportIds = new ArrayList<>();
        analyses.forEach(a -> {
            analysisIds.add(a.get("analysisId").asString());
            List<String> ids = new ArrayList<>();
            a.get("exports").forEach(e -> ids.add(e.get("exportId").asString()));
            exportIds.add(ids);
        });
        assertThat(analysisIds).containsExactly(newest.toString(), newer.toString(), older.toString());
        assertThat(exportIds).containsExactly(List.of(newestExport.toString()), List.of(),
                List.of(secondExport.toString(), firstExport.toString()));
        assertThat(analyses.get(0).get("exports").get(0).get("systemKey").asString()).isEqualTo("SKELETON-2");
        assertThat(analyses.get(1).get("exports")).isEqualTo(json.createArrayNode());
        JsonNode exports = analyses.get(2).get("exports");
        assertThat(analyses.get(2).get("drawingId").asString()).isEqualTo(drawing.toString());
        assertThat(exports.get(0).get("exportId").asString()).isEqualTo(secondExport.toString());
        assertThat(exports.get(0).get("latestLatsCheckResult").isNull()).isTrue();
        assertThat(exports.get(0).get("sha256").isNull()).isTrue();
        JsonNode shd = exports.get(1);
        assertThat(shd.get("exportId").asString()).isEqualTo(firstExport.toString());
        assertThat(shd.get("systemKey").asString()).isEqualTo("SKELETON-1");
        assertThat(shd.get("sha256").asString()).isEqualTo("sha-" + firstExport);
        assertThat(shd.get("targetVersion").asString()).isEqualTo("1.9.14.0");
        assertThat(shd.get("latestLatsCheckResult").asString()).isEqualTo("FAIL");
    }

    @Test
    void emptyProjectHasEmptyLists() throws Exception {
        LoginUser me = user(Role.USER);
        JsonNode d = detail(me, project(me, "빈 작업", T0));
        assertThat(d.get("documents")).isEqualTo(json.createArrayNode());
        assertThat(d.get("analyses")).isEqualTo(json.createArrayNode());
    }

    @Test
    void detailRefusals() throws Exception {
        UUID p = project(user(Role.USER), "남의 작업", T0);
        mvc.perform(as(user(Role.USER), get("/api/projects/" + p))).andExpect(status().isForbidden())
                .andExpect(jsonPath("$.code").value("FORBIDDEN"));
        mvc.perform(as(user(Role.VERIFIER), get("/api/projects/" + p))).andExpect(status().isForbidden())
                .andExpect(jsonPath("$.code").value("FORBIDDEN"));
        mvc.perform(get("/api/projects/" + UUID.randomUUID())).andExpect(status().isNotFound())
                .andExpect(jsonPath("$.code").value("NOT_FOUND"));
        mvc.perform(get("/api/projects/not-a-uuid")).andExpect(status().isNotFound())
                .andExpect(jsonPath("$.code").value("NOT_FOUND"));
    }

    // 도우미

    private JsonNode list(LoginUser user, String query) throws Exception {
        String body = mvc.perform(as(user, get("/api/projects" + (query.isEmpty() ? "" : "?" + query))))
                .andExpect(status().isOk()).andReturn().getResponse().getContentAsString(StandardCharsets.UTF_8);
        return json.readTree(body);
    }

    private JsonNode detail(LoginUser user, UUID project) throws Exception {
        String body = mvc.perform(as(user, get("/api/projects/" + project)))
                .andExpect(status().isOk()).andReturn().getResponse().getContentAsString(StandardCharsets.UTF_8);
        return json.readTree(body);
    }

    private static List<String> ids(JsonNode page) {
        List<String> ids = new ArrayList<>();
        page.get("items").forEach(i -> ids.add(i.get("projectId").asString()));
        return ids;
    }

    private UUID project(LoginUser owner, String name, Instant at) {
        UUID id = UUID.randomUUID();
        jdbc.update("INSERT INTO project (id, owner_id, name, created_at) VALUES (?, ?, ?, ?::timestamptz)", id, owner.id(), name,
                at.toString());
        return id;
    }

    private UUID document(UUID project, Instant at, String scopeJson) {
        UUID id = UUID.randomUUID();
        jdbc.update("""
                INSERT INTO document (id, project_id, role, object_key, file_name, file_size, scope_json, request_id, request_hash,
                                      created_at)
                VALUES (?, ?, 'DRAWING', ?, 'a.dxf', 10, ?::jsonb, ?, 'h', ?::timestamptz)""",
                id, project, "projects/%s/uploads/%s.dxf".formatted(project, id), scopeJson, UUID.randomUUID(), at.toString());
        return id;
    }

    private UUID analysis(UUID project, UUID drawing, String state, Instant at) {
        UUID id = UUID.randomUUID();
        jdbc.update("""
                INSERT INTO analysis (id, project_id, drawing_id, input_json, request_id, request_hash, state, stage, created_at)
                VALUES (?, ?, ?, '{}'::jsonb, ?, 'h', ?, 'LAYER_ROLES', ?::timestamptz)""",
                id, project, drawing, UUID.randomUUID(), state, at.toString());
        return id;
    }

    private UUID graph(UUID analysis, String key) {
        UUID id = UUID.randomUUID();
        jdbc.update("INSERT INTO system_graph (id, analysis_id, system_key, graph_json) VALUES (?, ?, ?, '{}'::jsonb)", id, analysis, key);
        return id;
    }

    private UUID export(UUID analysis, UUID graph, String format, String state, Instant at) {
        UUID id = UUID.randomUUID();
        boolean ready = "READY".equals(state);
        jdbc.update("""
                INSERT INTO export_run (id, analysis_id, system_graph_id, review_version, request_id, request_hash, format, state,
                                        snapshot_json, target_version, object_key, checksum_sha256, created_at)
                VALUES (?, ?, ?, 3, ?, 'h', ?, ?, '{}'::jsonb, ?, ?, ?, ?::timestamptz)""",
                id, analysis, graph, UUID.randomUUID(), format, state, "SHD".equals(format) ? "1.9.14.0" : null,
                ready ? "exports/%s.shd".formatted(id) : null, ready ? "sha-" + id : null, at.toString());
        return id;
    }

    private void check(UUID export, LoginUser by, String result, Instant at) {
        jdbc.update("""
                INSERT INTO lats_check (id, export_id, checked_by, app_version, result, file_sha256, checks_json, checked_at)
                VALUES (?, ?, ?, '1.9.14.0', ?, 'c', '{}'::jsonb, ?::timestamptz)""", UUID.randomUUID(), export, by.id(), result, at.toString());
    }

    private LoginUser user(Role role) {
        UUID id = UUID.randomUUID();
        String login = "l" + id.toString().substring(0, 8);
        jdbc.update("INSERT INTO app_user (id, auth_subject, role) VALUES (?, ?, ?)", id, login, role.name());
        return new LoginUser(id, login, "", role);
    }

    private static MockHttpServletRequestBuilder as(LoginUser user, MockHttpServletRequestBuilder req) {
        return req.with(authentication(user.authentication()));
    }
}
