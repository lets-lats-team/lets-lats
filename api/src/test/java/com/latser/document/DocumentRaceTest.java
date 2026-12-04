package com.latser.document;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.doAnswer;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.sql.Connection;
import java.sql.PreparedStatement;
import java.util.Optional;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.atomic.AtomicBoolean;

import javax.sql.DataSource;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.context.annotation.Import;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.bean.override.mockito.MockitoSpyBean;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.ResultActions;

import com.latser.SignedPut;
import com.latser.TestcontainersConfiguration;
import com.latser.common.ObjectStorage;
import com.latser.common.Skeleton;

import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;

/**
 * A02의 경합 분기를 순서대로 일으킨다. 동시 요청만으로는 어느 분기를 탔는지 정할 수 없어 저장소 호출 사이에 끼어든다.
 * 가짜 빈 때문에 문맥이 따로 뜬다. springdoc 변환기는 정적이라 문맥이 둘이면 openapi.json이 달라지므로 끈다(ProjectDeleteTest와 같다)
 */
@SpringBootTest(properties = "springdoc.api-docs.enabled=false")
@AutoConfigureMockMvc
@Import(TestcontainersConfiguration.class)
class DocumentRaceTest {

    static final JsonMapper JSON = JsonMapper.builder().build();

    @Autowired
    MockMvc mvc;

    @Autowired
    JdbcTemplate jdbc;

    @Autowired
    DataSource dataSource;

    /** 서버가 요청 해시를 만드는 것과 같은 변환기 */
    @Autowired
    JsonMapper json;

    @MockitoSpyBean
    DocumentRepository documents;

    @MockitoSpyBean
    ObjectStorage storage;

    UUID projectId;
    String project;

    @BeforeEach
    void newProject() throws Exception {
        projectId = UUID.fromString(body(postJson("/api/projects", "{\"name\": \"경합 시험\"}")).get("projectId").asString());
        project = "/api/projects/" + projectId;
    }

    @Test
    void insertLosingToOtherBodyIs409AndToSameBodyIsThatDocument() throws Exception {
        for (boolean sameBody : new boolean[] {false, true}) {
            String key = uploaded();
            UUID requestId = UUID.randomUUID();
            String body = document(key, requestId);
            String hash = sameBody ? Skeleton.sha256Hex(json.writeValueAsString(json.readValue(body, CreateDocumentRequest.class)))
                    : "other-body";
            UUID rival = UUID.randomUUID();
            AtomicBoolean first = new AtomicBoolean(true);
            // 첫 조회가 비어 있다고 답한 직후 같은 requestId의 다른 요청이 먼저 커밋한 것처럼 행을 넣는다
            doAnswer(call -> {
                Object result = call.callRealMethod();
                if (first.getAndSet(false)) {
                    jdbc.update("""
                            INSERT INTO document (id, project_id, role, object_key, file_name, file_size, request_id, request_hash)
                            VALUES (?, ?, 'DRAWING', ?, 'a.dxf', 10, ?, ?)""",
                            rival, projectId, key.replace(".dxf", "-rival.dxf"), requestId, hash);
                }
                return result;
            }).when(documents).findByRequest(any(), any());

            ResultActions result = postJson(project + "/documents", body);
            if (sameBody) {
                result.andExpect(status().isCreated()).andExpect(jsonPath("$.documentId").value(rival.toString()));
            } else {
                result.andExpect(status().isConflict()).andExpect(jsonPath("$.code").value("IDEMPOTENCY_CONFLICT"));
            }
        }
    }

    @Test
    void projectDeletedBeforeHeadObjectIs404() throws Exception {
        String key = body(postJson(project + "/uploads", upload())).get("objectKey").asString();
        doAnswer(call -> {
            jdbc.update("DELETE FROM project WHERE id = ?", projectId);
            return call.callRealMethod();
        }).when(storage).requireUploaded(anyString(), anyLong());
        postJson(project + "/documents", document(key, UUID.randomUUID())).andExpect(status().isNotFound());
    }

    @Test
    void projectDeletedAfterInsertConflictIs404() throws Exception {
        String key = uploaded();
        doAnswer(call -> {
            jdbc.update("DELETE FROM project WHERE id = ?", projectId);
            return Optional.empty();
        }).when(documents).insertIfAbsent(any(), any(), anyLong(), anyString(), anyString());
        postJson(project + "/documents", document(key, UUID.randomUUID())).andExpect(status().isNotFound());
    }

    /** A16이 project 행을 잡고 S3를 비운 뒤 아직 커밋하지 않은 때다. 다시 확인은 커밋을 기다려 404를 낸다 */
    @Test
    void deletionInProgressIsWaitedFor() throws Exception {
        String key = body(postJson(project + "/uploads", upload())).get("objectKey").asString();
        CountDownLatch locked = new CountDownLatch(1);
        CompletableFuture<Void> deletion = new CompletableFuture<>();
        doAnswer(call -> {
            CompletableFuture.runAsync(() -> {
                try (Connection c = dataSource.getConnection()) {
                    c.setAutoCommit(false);
                    try (PreparedStatement lock = c.prepareStatement("SELECT 1 FROM project WHERE id = ? FOR UPDATE");
                         PreparedStatement delete = c.prepareStatement("DELETE FROM project WHERE id = ?")) {
                        lock.setObject(1, projectId);
                        lock.executeQuery();
                        delete.setObject(1, projectId);
                        delete.executeUpdate();
                        locked.countDown();
                        Thread.sleep(500);
                        c.commit();
                    }
                    deletion.complete(null);
                } catch (Exception e) {
                    deletion.completeExceptionally(e);
                }
            });
            locked.await();
            return call.callRealMethod();
        }).when(storage).requireUploaded(anyString(), anyLong());
        postJson(project + "/documents", document(key, UUID.randomUUID())).andExpect(status().isNotFound());
        deletion.get();
        assertThat(jdbc.queryForObject("SELECT count(*) FROM project WHERE id = ?", Integer.class, projectId)).isZero();
    }

    private String uploaded() throws Exception {
        JsonNode ticket = body(postJson(project + "/uploads", upload()));
        SignedPut.put(ticket, 10);
        return ticket.get("objectKey").asString();
    }

    private static String upload() {
        return "{\"fileName\": \"a.dxf\", \"contentType\": \"application/dxf\", \"fileSize\": 10, \"role\": \"DRAWING\"}";
    }

    private static String document(String key, UUID requestId) {
        return "{\"objectKey\": \"%s\", \"fileName\": \"a.dxf\", \"role\": \"DRAWING\", \"requestId\": \"%s\"}".formatted(key, requestId);
    }

    private ResultActions postJson(String url, String json) throws Exception {
        return mvc.perform(post(url).contentType(MediaType.APPLICATION_JSON).content(json));
    }

    private static JsonNode body(ResultActions result) throws Exception {
        return JSON.readTree(result.andReturn().getResponse().getContentAsString());
    }
}
