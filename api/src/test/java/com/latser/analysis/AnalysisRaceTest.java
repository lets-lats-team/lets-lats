package com.latser.analysis;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.doAnswer;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.util.UUID;
import java.util.concurrent.atomic.AtomicBoolean;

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

import com.latser.TestcontainersConfiguration;
import com.latser.common.Skeleton;

import tools.jackson.databind.json.JsonMapper;

/**
 * A03에서 INSERT가 밀린 뒤의 해시 비교를 반드시 타게 한다. 첫 조회가 비어 있다고 답한 직후 같은 requestId의 다른 요청이
 * 먼저 커밋한 것처럼 행을 넣는다. 가짜 빈 때문에 문맥이 따로 떠서 springdoc을 끈다(DocumentRaceTest와 같다)
 */
@SpringBootTest(properties = "springdoc.api-docs.enabled=false")
@AutoConfigureMockMvc
@Import(TestcontainersConfiguration.class)
class AnalysisRaceTest {

    static final JsonMapper JSON = JsonMapper.builder().build();

    @Autowired
    MockMvc mvc;

    @Autowired
    JdbcTemplate jdbc;

    @MockitoSpyBean
    AnalysisRepository analyses;

    @Test
    void insertLosingToOtherBodyIs409AndToSameBodyIsThatAnalysis() throws Exception {
        UUID projectId = UUID.fromString(JSON.readTree(postJson("/api/projects", "{\"name\": \"분석 경합 시험\"}")
                .andReturn().getResponse().getContentAsString()).get("projectId").asString());
        UUID drawing = UUID.randomUUID();
        jdbc.update("""
                INSERT INTO document (id, project_id, role, object_key, file_name, file_size, request_id, request_hash)
                VALUES (?, ?, 'DRAWING', ?, 'a.dwg', 10, ?, 'seed')""",
                drawing, projectId, "projects/%s/uploads/%s.dwg".formatted(projectId, drawing), UUID.randomUUID());

        for (boolean sameBody : new boolean[] {false, true}) {
            UUID requestId = UUID.randomUUID();
            // 키가 이미 정렬되고 값 없는 키가 없는 본문이라 서버의 정규화 결과와 글자가 같다
            String body = "{\"drawingId\":\"%s\",\"requestId\":\"%s\"}".formatted(drawing, requestId);
            String hash = sameBody ? Skeleton.sha256Hex(body) : "other-body";
            UUID rival = UUID.randomUUID();
            AtomicBoolean first = new AtomicBoolean(true);
            doAnswer(call -> {
                Object result = call.callRealMethod();
                if (first.getAndSet(false)) {
                    jdbc.update("""
                            INSERT INTO analysis (id, project_id, drawing_id, input_json, request_id, request_hash, state)
                            VALUES (?, ?, ?, '{}', ?, ?, 'QUEUED')""", rival, projectId, drawing, requestId, hash);
                }
                return result;
            }).when(analyses).findByRequest(any(), any());

            ResultActions result = postJson("/api/projects/" + projectId + "/analyses", body);
            if (sameBody) {
                result.andExpect(status().isAccepted()).andExpect(jsonPath("$.analysisId").value(rival.toString()));
            } else {
                result.andExpect(status().isConflict()).andExpect(jsonPath("$.code").value("IDEMPOTENCY_CONFLICT"));
            }
            assertThat(jdbc.queryForObject("SELECT count(*) FROM analysis WHERE request_id = ?", Integer.class, requestId))
                    .isEqualTo(1);
        }
    }

    private ResultActions postJson(String url, String json) throws Exception {
        return mvc.perform(post(url).contentType(MediaType.APPLICATION_JSON).content(json));
    }
}
