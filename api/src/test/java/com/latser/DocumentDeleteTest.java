package com.latser;

import static org.assertj.core.api.Assertions.assertThat;
import static org.awaitility.Awaitility.await;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyCollection;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.startsWith;
import static org.mockito.Mockito.clearInvocations;
import static org.mockito.Mockito.doAnswer;
import static org.mockito.Mockito.doNothing;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.anonymous;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.authentication;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.delete;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.util.List;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.context.annotation.Import;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.test.context.bean.override.mockito.MockitoSpyBean;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.ResultActions;

import com.latser.auth.LoginUser;
import com.latser.auth.Role;
import com.latser.common.ObjectStorage;
import com.latser.common.Skeleton;

/** A02B 문서 하나 삭제. S3는 호출만 기록한다(실제 삭제는 ObjectStorageDeleteTest가 본다) */
// S3 가짜 객체로 문맥이 따로 뜬다. springdoc 변환기는 정적이라 이 문맥에서는 끈다(ProjectDeleteTest와 같다)
@SpringBootTest(properties = "springdoc.api-docs.enabled=false")
@AutoConfigureMockMvc
@Import(TestcontainersConfiguration.class)
class DocumentDeleteTest {

    @Autowired
    MockMvc mvc;

    @Autowired
    JdbcTemplate jdbc;

    @MockitoSpyBean
    ObjectStorage storage;

    @MockitoSpyBean
    JdbcClient client;

    UUID project;
    UUID drawing;
    UUID boq;

    @BeforeEach
    void seed() {
        doNothing().when(storage).deletePrefixes(anyCollection());
        project = UUID.randomUUID();
        jdbc.update("INSERT INTO project (id, owner_id, name) VALUES (?, ?, '문서 삭제 시험')", project, Skeleton.SEED_USER);
        drawing = document("DRAWING", "dxf");
        boq = document("BOQ", "pdf");
    }

    @Test
    void ownerDeletesOnlyThatDocumentAndItsFile() throws Exception {
        mvc.perform(delete(path(boq))).andExpect(status().isNoContent());
        assertThat(documents()).containsExactly(drawing);
        verify(storage).deletePrefixes(List.of(key(boq, "pdf")));
        mvc.perform(delete(path(boq))).andExpect(status().isNotFound());

        mvc.perform(delete(path(drawing))).andExpect(status().isNoContent());
        assertThat(documents()).isEmpty();
    }

    @Test
    void projectListReflectsDrawingDeletionWithOneQueryPerPage() throws Exception {
        UUID owner = UUID.randomUUID();
        jdbc.update("INSERT INTO app_user (id, auth_subject, role) VALUES (?, ?, 'USER')", owner, owner.toString());
        jdbc.update("UPDATE project SET owner_id = ? WHERE id = ?", owner, project);
        jdbc.update("INSERT INTO project (id, owner_id, name, created_at) VALUES (?, ?, '빈 작업', '2026-01-01')",
                UUID.randomUUID(), owner);
        LoginUser user = new LoginUser(owner, owner.toString(), "", Role.USER);
        UUID newer = document("DRAWING", "dxf");
        jdbc.update("UPDATE document SET created_at = '2026-01-01', file_name = 'a.dxf', revision_label = 'R1' WHERE id = ?", drawing);
        jdbc.update("UPDATE document SET file_name = 'b.dxf', revision_label = 'R2' WHERE id = ?", newer);

        clearInvocations(client);
        mvc.perform(get("/api/projects").with(authentication(user.authentication())))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.items.length()").value(2))
                .andExpect(jsonPath("$.items[0].latestDrawing.documentId").value(newer.toString()));
        verify(client, times(1)).sql(anyString());

        mvc.perform(delete(path(newer)).with(authentication(user.authentication()))).andExpect(status().isNoContent());
        mvc.perform(get("/api/projects").with(authentication(user.authentication())))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.items[0].latestDrawing.documentId").value(drawing.toString()))
                .andExpect(jsonPath("$.items[0].latestDrawing.fileName").value("a.dxf"))
                .andExpect(jsonPath("$.items[0].latestDrawing.revisionLabel").value("R1"));
        mvc.perform(delete(path(drawing)).with(authentication(user.authentication()))).andExpect(status().isNoContent());
        mvc.perform(get("/api/projects").with(authentication(user.authentication())))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.items[0].latestDrawing").value(org.hamcrest.Matchers.nullValue()));
        assertThat(documents()).containsExactly(boq);
    }

    @Test
    void analysisWaitsForOptionalDocumentDeletion() throws Exception {
        var deleting = new CountDownLatch(1);
        try (var pool = Executors.newVirtualThreadPerTaskExecutor()) {
            var analysis = pool.submit(() -> {
                assertThat(deleting.await(10, TimeUnit.SECONDS)).isTrue();
                return startAnalysis();
            });
            doAnswer(call -> {
                waitForBlockedRequest(deleting);
                return null;
            }).when(storage).deletePrefixes(anyCollection());

            mvc.perform(delete(path(boq))).andExpect(status().isNoContent());
            analysis.get(10, TimeUnit.SECONDS).andExpect(status().isNotFound());
            assertThat(jdbc.queryForObject("SELECT count(*) FROM analysis WHERE project_id = ?", Integer.class, project)).isZero();
        }
    }

    @Test
    void deletionWaitsForAnalysisAndKeepsItsDocument() throws Exception {
        var registering = new CountDownLatch(1);
        try (var pool = Executors.newVirtualThreadPerTaskExecutor()) {
            var deletion = pool.submit(() -> {
                assertThat(registering.await(10, TimeUnit.SECONDS)).isTrue();
                return mvc.perform(delete(path(boq)));
            });
            // 문서 확인을 마친 뒤 분석 행의 외래 키 잠금이 생기기 전에 삭제를 요청한다.
            doAnswer(call -> {
                waitForBlockedRequest(registering);
                return call.callRealMethod();
            }).when(client).sql(startsWith("INSERT INTO analysis "));

            startAnalysis().andExpect(status().isAccepted());
            deletion.get(10, TimeUnit.SECONDS).andExpect(status().isConflict())
                    .andExpect(jsonPath("$.code").value("DOCUMENT_IN_USE"));
            assertThat(documents()).containsExactlyInAnyOrder(drawing, boq);
            verify(storage, never()).deletePrefixes(any());
        }
    }

    private ResultActions startAnalysis() throws Exception {
        return mvc.perform(post("/api/projects/{id}/analyses", project).contentType("application/json")
                .content("""
                        {"drawingId":"%s","documentIds":["%s"],"requestId":"%s"}
                        """.formatted(drawing, boq, UUID.randomUUID())));
    }

    // 상대 요청이 이 트랜잭션의 잠금을 기다리는 것을 확인한 뒤 커밋한다.
    private void waitForBlockedRequest(CountDownLatch ready) {
        int pid = jdbc.queryForObject("SELECT pg_backend_pid()", Integer.class);
        ready.countDown();
        await().atMost(10, TimeUnit.SECONDS).until(() -> jdbc.queryForObject("""
                SELECT EXISTS (SELECT 1 FROM pg_stat_activity WHERE ? = ANY(pg_blocking_pids(pid)))
                """, Boolean.class, pid));
    }

    @ParameterizedTest
    @ValueSource(strings = {"QUEUED", "RUNNING", "REVIEW"})
    void usedDocumentsAre409(String state) throws Exception {
        analysis(state);
        for (UUID id : List.of(drawing, boq)) {
            mvc.perform(delete(path(id))).andExpect(status().isConflict()).andExpect(jsonPath("$.code").value("DOCUMENT_IN_USE"));
        }
        assertThat(documents()).containsExactlyInAnyOrder(drawing, boq);
        verify(storage, never()).deletePrefixes(any());
    }

    @Test
    void afterFailedAnalysisOnlyOptionalDocumentCanGo() throws Exception {
        analysis("FAILED");
        mvc.perform(delete(path(drawing))).andExpect(status().isConflict());
        mvc.perform(delete(path(boq))).andExpect(status().isNoContent());
        assertThat(documents()).containsExactly(drawing);
    }

    @Test
    void documentWithEvidenceIs409() throws Exception {
        jdbc.update("INSERT INTO source_ref (id, document_id, kind, location_json) VALUES (?, ?, 'CAD', '{}'::jsonb)", UUID.randomUUID(), boq);
        mvc.perform(delete(path(boq))).andExpect(status().isConflict());
    }

    @Test
    void strangersAndOtherProjectsCannotDelete() throws Exception {
        UUID id = UUID.randomUUID();
        String name = "d" + id.toString().substring(0, 8);
        jdbc.update("INSERT INTO app_user (id, auth_subject, role) VALUES (?, ?, 'USER')", id, name);
        LoginUser stranger = new LoginUser(id, name, "", Role.USER);
        UUID otherProject = UUID.randomUUID();
        jdbc.update("INSERT INTO project (id, owner_id, name) VALUES (?, ?, '다른 작업')", otherProject, Skeleton.SEED_USER);

        mvc.perform(delete(path(boq)).with(anonymous())).andExpect(status().isUnauthorized());
        mvc.perform(delete(path(boq)).with(authentication(stranger.authentication()))).andExpect(status().isForbidden());
        mvc.perform(delete("/api/projects/%s/documents/%s".formatted(otherProject, boq))).andExpect(status().isNotFound());
        assertThat(documents()).hasSize(2);
        verify(storage, never()).deletePrefixes(any());
    }

    @Test
    void storageFailureKeepsDocument() throws Exception {
        doThrow(new IllegalStateException("S3 삭제 실패 1건")).when(storage).deletePrefixes(anyCollection());
        mvc.perform(delete(path(boq))).andExpect(status().isServiceUnavailable())
                .andExpect(jsonPath("$.code").value("STORAGE_DELETE_FAILED"));
        assertThat(documents()).hasSize(2);
    }

    private UUID document(String role, String ext) {
        UUID id = UUID.randomUUID();
        jdbc.update("""
                INSERT INTO document (id, project_id, role, object_key, file_name, file_size, request_id, request_hash)
                VALUES (?, ?, ?, ?, ?, 10, ?, 'h')""", id, project, role, key(id, ext), "a." + ext, UUID.randomUUID());
        return id;
    }

    private void analysis(String state) {
        jdbc.update("""
                INSERT INTO analysis (id, project_id, drawing_id, input_json, request_id, request_hash, state)
                VALUES (?, ?, ?, ?::jsonb, ?, 'h', ?)""", UUID.randomUUID(), project, drawing,
                "{\"documentIds\": [\"%s\"]}".formatted(boq), UUID.randomUUID(), state);
    }

    private List<UUID> documents() {
        return jdbc.queryForList("SELECT id FROM document WHERE project_id = ?", UUID.class, project);
    }

    private String key(UUID id, String ext) {
        return "projects/%s/uploads/%s.%s".formatted(project, id, ext);
    }

    private String path(UUID document) {
        return "/api/projects/%s/documents/%s".formatted(project, document);
    }
}
