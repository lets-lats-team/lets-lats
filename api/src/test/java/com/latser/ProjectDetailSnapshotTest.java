package com.latser;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.doAnswer;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.nio.charset.StandardCharsets;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;

import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.context.annotation.Import;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.bean.override.mockito.MockitoSpyBean;
import org.springframework.test.web.servlet.MockMvc;

import com.latser.common.Scope;
import com.latser.common.Skeleton;

import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;

/**
 * A11은 권한 판정과 네 번의 조회를 한 스냅샷(REPEATABLE READ)에서 읽는다. 문서 행을 읽는 중에 멈추고
 * 다른 연결로 새 문서와 그 문서의 분석을 커밋한 뒤 이어 가면 응답에 둘 다 없어야 한다.
 */
// JsonMapper 가짜 객체로 문맥이 따로 뜬다. springdoc 변환기는 정적이라 이 문맥에서는 끈다(ProjectDeleteTest와 같다)
@SpringBootTest(properties = "springdoc.api-docs.enabled=false")
@AutoConfigureMockMvc
@Import(TestcontainersConfiguration.class)
class ProjectDetailSnapshotTest {

    @Autowired
    MockMvc mvc;

    @Autowired
    JdbcTemplate jdbc;

    @MockitoSpyBean
    JsonMapper json;

    @Test
    void rowsCommittedDuringDetailAreNotMixedIn() throws Exception {
        UUID project = UUID.randomUUID();
        jdbc.update("INSERT INTO project (id, owner_id, name) VALUES (?, ?, '스냅샷 시험')", project, Skeleton.SEED_USER);
        UUID first = document(project);

        CountDownLatch inside = new CountDownLatch(1);
        CountDownLatch release = new CountDownLatch(1);
        // 문서의 scope를 읽을 때 멈춘다. 이때는 이미 프로젝트 행을 읽어 스냅샷이 잡혀 있다
        doAnswer(inv -> {
            inside.countDown();
            assertThat(release.await(10, TimeUnit.SECONDS)).isTrue();
            return inv.callRealMethod();
        }).when(json).readValue(anyString(), eq(Scope.class));

        ExecutorService pool = Executors.newSingleThreadExecutor();
        try {
            Future<String> body = pool.submit(() -> mvc.perform(get("/api/projects/" + project)).andExpect(status().isOk())
                    .andReturn().getResponse().getContentAsString(StandardCharsets.UTF_8));
            assertThat(inside.await(10, TimeUnit.SECONDS)).isTrue();
            UUID late = document(project);
            jdbc.update("""
                    INSERT INTO analysis (id, project_id, drawing_id, input_json, request_id, request_hash, state)
                    VALUES (?, ?, ?, '{}'::jsonb, ?, 'h', 'QUEUED')""", UUID.randomUUID(), project, late, UUID.randomUUID());
            release.countDown();

            JsonNode d = json.readTree(body.get(10, TimeUnit.SECONDS));
            assertThat(d.get("documents")).hasSize(1);
            assertThat(d.get("documents").get(0).get("documentId").asString()).isEqualTo(first.toString());
            assertThat(d.get("analyses")).isEqualTo(json.createArrayNode());
        } finally {
            release.countDown();
            pool.shutdownNow();
        }
    }

    private UUID document(UUID project) {
        UUID id = UUID.randomUUID();
        jdbc.update("""
                INSERT INTO document (id, project_id, role, object_key, file_name, file_size, request_id, request_hash)
                VALUES (?, ?, 'DRAWING', ?, 'a.dxf', 10, ?, 'h')""",
                id, project, "projects/%s/uploads/%s.dxf".formatted(project, id), UUID.randomUUID());
        return id;
    }
}
