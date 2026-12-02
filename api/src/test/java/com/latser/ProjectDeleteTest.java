package com.latser;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.catchThrowable;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyCollection;
import static org.mockito.Mockito.clearInvocations;
import static org.mockito.Mockito.doAnswer;
import static org.mockito.Mockito.doNothing;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.anonymous;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.authentication;
import static org.springframework.security.test.web.servlet.setup.SecurityMockMvcConfigurers.springSecurity;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.delete;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.util.Collection;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.sql.SQLException;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.mockito.ArgumentCaptor;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.context.annotation.Import;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.bean.override.mockito.MockitoSpyBean;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.context.WebApplicationContext;

import com.latser.auth.LoginUser;
import com.latser.auth.Role;
import com.latser.common.ObjectStorage;
import com.latser.common.Skeleton;

/**
 * A16 프로젝트 즉시 삭제(D-053). 모든 표에 행을 넣은 프로젝트를 SQL로 만들고 지운다.
 * S3는 호출만 기록한다. 실제 삭제는 ObjectStorageDeleteTest가 MinIO로 본다.
 */
// S3 가짜 객체로 문맥이 따로 뜬다. springdoc 변환기는 정적이라 문맥이 둘이면 openapi.json이 달라지므로 이 문맥에서는 끈다(AuthTest와 같다)
@SpringBootTest(properties = "springdoc.api-docs.enabled=false")
@AutoConfigureMockMvc
@Import(TestcontainersConfiguration.class)
class ProjectDeleteTest {

    /** 행 수를 세는 표. 이 프로젝트에 딸린 행만 센다 */
    static final Map<String, String> COUNTS = new LinkedHashMap<>();

    static {
        String analyses = "(SELECT id FROM analysis WHERE project_id = ?)";
        COUNTS.put("project", "SELECT count(*) FROM project WHERE id = ?");
        COUNTS.put("document", "SELECT count(*) FROM document WHERE project_id = ?");
        COUNTS.put("analysis", "SELECT count(*) FROM analysis WHERE project_id = ?");
        COUNTS.put("system_graph", "SELECT count(*) FROM system_graph WHERE analysis_id IN " + analyses);
        COUNTS.put("drawing_layer", "SELECT count(*) FROM drawing_layer WHERE analysis_id IN " + analyses);
        COUNTS.put("document_value", "SELECT count(*) FROM document_value WHERE analysis_id IN " + analyses);
        COUNTS.put("review_item", "SELECT count(*) FROM review_item WHERE analysis_id IN " + analyses);
        COUNTS.put("review_revision", "SELECT count(*) FROM review_revision WHERE analysis_id IN " + analyses);
        COUNTS.put("export_run", "SELECT count(*) FROM export_run WHERE analysis_id IN " + analyses);
        COUNTS.put("lats_check", "SELECT count(*) FROM lats_check WHERE export_id IN (SELECT id FROM export_run WHERE analysis_id IN "
                + analyses + ")");
        COUNTS.put("event_log", "SELECT count(*) FROM event_log WHERE project_id = ?");
    }

    @Autowired
    MockMvc mvc;

    @Autowired
    JdbcTemplate jdbc;

    @Autowired
    WebApplicationContext context;

    @MockitoSpyBean
    ObjectStorage storage;

    /** 지울 프로젝트(시드 사용자 소유)와 남아야 할 프로젝트 */
    Seeded target;
    Seeded other;

    record Seeded(UUID project, UUID analysis, UUID reusingAnalysis, UUID export, UUID docRef, UUID manualRef) {
    }

    @BeforeEach
    void seed() {
        doNothing().when(storage).deletePrefixes(anyCollection());
        target = seedProject(Skeleton.SEED_USER);
        other = seedProject(Skeleton.SEED_USER);
        // 다른 프로젝트의 분석이 지울 프로젝트 분석을 재사용했다
        jdbc.update("UPDATE analysis SET reused_from = ? WHERE id = ?", target.analysis(), other.analysis());
        clearInvocations(storage);
    }

    @Test
    void ownerDeletesEveryRowAndAllPrefixes() throws Exception {
        Map<String, Long> otherBefore = counts(other.project());

        mvc.perform(delete(path(target))).andExpect(status().isNoContent());

        assertThat(counts(target.project()).values()).allMatch(n -> n == 0);
        assertThat(sourceRefs(target)).isZero();
        assertThat(counts(other.project())).isEqualTo(otherBefore);
        assertThat(sourceRefs(other)).isEqualTo(2);
        assertThat(jdbc.queryForObject("SELECT reused_from FROM analysis WHERE id = ?", UUID.class, other.analysis())).isNull();
        assertThat(jdbc.queryForObject("SELECT reused_from FROM analysis WHERE id = ?", UUID.class, other.reusingAnalysis()))
                .isEqualTo(other.analysis());

        @SuppressWarnings("unchecked")
        ArgumentCaptor<Collection<String>> prefixes = ArgumentCaptor.forClass(Collection.class);
        verify(storage).deletePrefixes(prefixes.capture());
        assertThat(prefixes.getValue()).containsExactlyInAnyOrder(
                "projects/%s/".formatted(target.project()),
                "analyses/%s/".formatted(target.analysis()),
                "analyses/%s/".formatted(target.reusingAnalysis()),
                "exports/%s".formatted(target.export()));
        // 지금 키를 만드는 곳(문서 등록, 워커 출력)의 형식이 모두 접두어 안이다
        assertThat(jdbc.queryForList("SELECT object_key FROM document WHERE project_id = ?", String.class, other.project()))
                .allMatch(k -> k.startsWith("projects/%s/uploads/".formatted(other.project())));
    }

    @Test
    void refusedRequestsChangeNothing() throws Exception {
        Map<String, Long> before = counts(target.project());
        LoginUser stranger = user(Role.USER);
        LoginUser verifier = user(Role.VERIFIER);

        mvc.perform(delete(path(target)).with(anonymous())).andExpect(status().isUnauthorized())
                .andExpect(jsonPath("$.code").value("UNAUTHENTICATED"));
        mvc.perform(as(stranger, delete(path(target)))).andExpect(status().isForbidden())
                .andExpect(jsonPath("$.code").value("FORBIDDEN"));
        mvc.perform(as(verifier, delete(path(target)))).andExpect(status().isForbidden())
                .andExpect(jsonPath("$.code").value("FORBIDDEN"));
        // 기본 요청은 CSRF 헤더를 붙이므로 기본값 없는 MockMvc로 헤더 없이 보낸다
        MockMvc noDefaults = MockMvcBuilders.webAppContextSetup(context).apply(springSecurity()).build();
        noDefaults.perform(as(TestcontainersConfiguration.SEED_LOGIN, delete(path(target)))).andExpect(status().isForbidden())
                .andExpect(jsonPath("$.code").value("CSRF_TOKEN_INVALID"));
        mvc.perform(delete("/api/projects/" + UUID.randomUUID())).andExpect(status().isNotFound())
                .andExpect(jsonPath("$.code").value("NOT_FOUND"));

        assertThat(counts(target.project())).isEqualTo(before);
        verify(storage, never()).deletePrefixes(any());
    }

    @Test
    void deletingTwiceIs404() throws Exception {
        mvc.perform(delete(path(target))).andExpect(status().isNoContent());
        mvc.perform(delete(path(target))).andExpect(status().isNotFound());
    }

    @ParameterizedTest
    @CsvSource({"analysis, QUEUED", "analysis, RUNNING", "export_run, QUEUED", "export_run, RUNNING"})
    void busyProjectIs409(String table, String state) throws Exception {
        UUID row = "analysis".equals(table) ? target.analysis() : target.export();
        jdbc.update("UPDATE " + table + " SET state = ? WHERE id = ?", state, row);
        Map<String, Long> before = counts(target.project());

        mvc.perform(delete(path(target))).andExpect(status().isConflict()).andExpect(jsonPath("$.code").value("PROJECT_BUSY"));

        assertThat(counts(target.project())).isEqualTo(before);
        verify(storage, never()).deletePrefixes(any());
    }

    @Test
    void storageFailureRollsBackAndRetryWorks() throws Exception {
        Map<String, Long> before = counts(target.project());
        doThrow(new IllegalStateException("S3 삭제 실패 1건")).when(storage).deletePrefixes(anyCollection());

        mvc.perform(delete(path(target))).andExpect(status().isServiceUnavailable())
                .andExpect(jsonPath("$.code").value("STORAGE_DELETE_FAILED"));
        assertThat(counts(target.project())).isEqualTo(before);
        assertThat(sourceRefs(target)).isEqualTo(2);

        doNothing().when(storage).deletePrefixes(anyCollection());
        mvc.perform(delete(path(target))).andExpect(status().isNoContent());
        assertThat(counts(target.project()).values()).allMatch(n -> n == 0);
    }

    @Test
    void concurrentDeletesGive204And404() throws Exception {
        CountDownLatch inStorage = new CountDownLatch(1);
        CountDownLatch release = new CountDownLatch(1);
        doAnswer(inv -> {
            inStorage.countDown();
            // 첫 요청은 잠금을 쥔 채 여기서 멈춘다. 둘째 요청이 잠금을 기다리는 것을 본 뒤 풀어 준다
            assertThat(release.await(10, TimeUnit.SECONDS)).isTrue();
            return null;
        }).when(storage).deletePrefixes(anyCollection());

        ExecutorService pool = Executors.newFixedThreadPool(2);
        try {
            Future<Integer> first = pool.submit(() -> mvc.perform(delete(path(target))).andReturn().getResponse().getStatus());
            assertThat(inStorage.await(10, TimeUnit.SECONDS)).isTrue();
            Future<Integer> second = pool.submit(() -> mvc.perform(delete(path(target))).andReturn().getResponse().getStatus());
            boolean waiting = false;
            for (int i = 0; i < 200 && !waiting; i++) {
                waiting = jdbc.queryForObject("""
                        SELECT EXISTS (SELECT 1 FROM pg_stat_activity
                        WHERE wait_event_type = 'Lock' AND query LIKE 'SELECT owner_id FROM project%')""", Boolean.class);
                if (!waiting) {
                    Thread.sleep(25);
                }
            }
            release.countDown();
            assertThat(waiting).as("둘째 요청이 프로젝트 행 잠금을 기다림").isTrue();
            assertThat(List.of(first.get(), second.get())).containsExactly(204, 404);
        } finally {
            release.countDown();
            pool.shutdown();
        }
    }

    @Test
    void insertUnderDeletedProjectIsForeignKeyViolation() throws Exception {
        // A02, A03, A06이 소유자 확인 뒤 INSERT 전에 A16이 커밋한 경우다. ApiExceptionHandler가 이 SQLState를 404로 바꾼다
        mvc.perform(delete(path(target))).andExpect(status().isNoContent());
        Throwable e = catchThrowable(() -> jdbc.update("""
                INSERT INTO document (id, project_id, role, object_key, file_name, file_size, request_id, request_hash)
                VALUES (?, ?, 'DRAWING', 'k', 'a.dxf', 10, ?, 'h')""", UUID.randomUUID(), target.project(), UUID.randomUUID()));
        assertThat(e).isInstanceOf(DataIntegrityViolationException.class);
        assertThat(((DataIntegrityViolationException) e).getMostSpecificCause()).isInstanceOf(SQLException.class)
                .extracting(c -> ((SQLException) c).getSQLState()).isEqualTo("23503");
    }

    private Seeded seedProject(UUID owner) {
        UUID project = UUID.randomUUID();
        UUID doc = UUID.randomUUID();
        UUID analysis = UUID.randomUUID();
        UUID reusing = UUID.randomUUID();
        UUID graph = UUID.randomUUID();
        UUID item = UUID.randomUUID();
        UUID export = UUID.randomUUID();
        UUID docRef = UUID.randomUUID();
        UUID manualRef = UUID.randomUUID();
        jdbc.update("INSERT INTO project (id, owner_id, name) VALUES (?, ?, '삭제 시험')", project, owner);
        jdbc.update("""
                INSERT INTO document (id, project_id, role, object_key, file_name, file_size, request_id, request_hash)
                VALUES (?, ?, 'DRAWING', ?, 'a.dxf', 10, ?, 'h')""", doc, project, "projects/%s/uploads/%s.dxf".formatted(project, doc),
                UUID.randomUUID());
        for (UUID a : List.of(analysis, reusing)) {
            jdbc.update("""
                    INSERT INTO analysis (id, project_id, drawing_id, input_json, request_id, request_hash, state, reused_from)
                    VALUES (?, ?, ?, '{}'::jsonb, ?, 'h', 'REVIEW', ?)""", a, project, doc, UUID.randomUUID(), a == reusing ? analysis : null);
        }
        jdbc.update("INSERT INTO system_graph (id, analysis_id, system_key, graph_json) VALUES (?, ?, 'S-1', '{}'::jsonb)", graph, analysis);
        jdbc.update("INSERT INTO drawing_layer (analysis_id, layer_name, entity_counts) VALUES (?, 'PIPE', '{}'::jsonb)", analysis);
        jdbc.update("INSERT INTO source_ref (id, document_id, kind, location_json) VALUES (?, ?, 'CAD', '{}'::jsonb)", docRef, doc);
        jdbc.update("INSERT INTO source_ref (id, document_id, kind, location_json) VALUES (?, NULL, 'MANUAL', '{\"note\": \"현장 실측\"}'::jsonb)",
                manualRef);
        jdbc.update("""
                INSERT INTO document_value (id, analysis_id, source_ref_id, value_key, raw_value)
                VALUES (?, ?, ?, 'DIAMETER', '12.70')""", UUID.randomUUID(), analysis, docRef);
        jdbc.update("""
                INSERT INTO review_item (id, analysis_id, system_graph_id, target_key, kind, status, original_json, source_ref_ids)
                VALUES (?, ?, ?, 'S01', 'CAD_VALUE', 'PENDING', '{}'::jsonb, ?::jsonb)""", item, analysis, graph, "[\"%s\"]".formatted(manualRef));
        jdbc.update("""
                INSERT INTO review_revision (analysis_id, revision_no, item_id, changed_by, before_json, after_json, reason)
                VALUES (?, 1, ?, ?, '{}'::jsonb, '{}'::jsonb, '시험')""", analysis, item, owner);
        jdbc.update("""
                INSERT INTO export_run (id, analysis_id, system_graph_id, review_version, request_id, request_hash, format, state,
                                        snapshot_json, target_version, object_key, checksum_sha256)
                VALUES (?, ?, ?, 0, ?, 'h', 'SHD', 'READY', '{}'::jsonb, '1.9.14.0', ?, 'c')""", export, analysis, graph, UUID.randomUUID(),
                "exports/%s.shd".formatted(export));
        jdbc.update("""
                INSERT INTO lats_check (id, export_id, checked_by, app_version, result, file_sha256, checks_json)
                VALUES (?, ?, ?, '1.9.14.0', 'PASS', 'c', '{}'::jsonb)""", UUID.randomUUID(), export, owner);
        jdbc.update("INSERT INTO event_log (id, project_id, analysis_id, event_type) VALUES (?, ?, ?, 'review_changed')",
                UUID.randomUUID(), project, analysis);
        jdbc.update("INSERT INTO event_log (id, project_id, analysis_id, event_type) VALUES (?, ?, NULL, 'project_opened')",
                UUID.randomUUID(), project);
        return new Seeded(project, analysis, reusing, export, docRef, manualRef);
    }

    private Map<String, Long> counts(UUID project) {
        Map<String, Long> counts = new LinkedHashMap<>();
        COUNTS.forEach((table, sql) -> counts.put(table, jdbc.queryForObject(sql, Long.class, project)));
        return counts;
    }

    /** 근거 위치는 project_id가 없어 ID로 센다 */
    private long sourceRefs(Seeded s) {
        return jdbc.queryForObject("SELECT count(*) FROM source_ref WHERE id IN (?, ?)", Long.class, s.docRef(), s.manualRef());
    }

    private static String path(Seeded s) {
        return "/api/projects/" + s.project();
    }

    private LoginUser user(Role role) {
        UUID id = UUID.randomUUID();
        jdbc.update("INSERT INTO app_user (id, auth_subject, role) VALUES (?, ?, ?)", id, "d" + id.toString().substring(0, 8), role.name());
        return new LoginUser(id, "d" + id.toString().substring(0, 8), "", role);
    }

    private static MockHttpServletRequestBuilder as(LoginUser user, MockHttpServletRequestBuilder req) {
        return req.with(authentication(user.authentication()));
    }
}
