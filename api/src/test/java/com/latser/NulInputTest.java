package com.latser;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.util.UUID;

import jakarta.servlet.http.Cookie;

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

/** PostgreSQL text와 jsonb는 NUL 문자(U+0000)를 저장하지 못한다. 저장하는 문자열에 NUL이 오면 500이 아니라 400이다 */
@SpringBootTest
@AutoConfigureMockMvc
@Import(TestcontainersConfiguration.class)
class NulInputTest {

    static final JsonMapper JSON = JsonMapper.builder().build();
    /** JSON 본문 안의 U+0000 이스케이프 */
    static final String NUL = "\\u0000";

    @Autowired
    MockMvc mvc;

    @Autowired
    JdbcTemplate jdbc;

    String project;

    @BeforeEach
    void newProject() throws Exception {
        project = "/api/projects/" + body(postJson("/api/projects", "{\"name\": \"NUL 시험\"}").andExpect(status().isCreated()))
                .get("projectId").asString();
    }

    @Test
    void projectNameAndExternalRef() throws Exception {
        int before = jdbc.queryForObject("SELECT count(*) FROM project", Integer.class);
        rejected(postJson("/api/projects", "{\"name\": \"a%sb\"}".formatted(NUL)));
        rejected(postJson("/api/projects", "{\"name\": \"a\", \"externalRef\": \"R%s1\"}".formatted(NUL)));
        assertThat(jdbc.queryForObject("SELECT count(*) FROM project", Integer.class)).isEqualTo(before);
    }

    @Test
    void documentFileNameAndRevisionLabel() throws Exception {
        for (String[] names : new String[][] {{"a" + NUL + ".dwg", "null"}, {"a.dwg", "\"2026" + NUL + "\""}}) {
            JsonNode ticket = body(postJson(project + "/uploads", """
                    {"fileName": "a.dwg", "contentType": "application/octet-stream", "fileSize": 10, "role": "DRAWING"}""")
                    .andExpect(status().isOk()));
            SignedPut.put(ticket, 10);
            rejected(postJson(project + "/documents", """
                    {"objectKey": "%s", "fileName": "%s", "role": "DRAWING", "revisionLabel": %s, "requestId": "%s"}"""
                    .formatted(ticket.get("objectKey").asString(), names[0], names[1], UUID.randomUUID())));
        }
        assertThat(jdbc.queryForObject("SELECT count(*) FROM document WHERE project_id = ?::uuid", Integer.class,
                project.substring("/api/projects/".length()))).isZero();
    }

    @Test
    void analysisInputStoredAsJsonb() throws Exception {
        UUID projectId = UUID.fromString(project.substring("/api/projects/".length()));
        UUID drawing = UUID.randomUUID();
        jdbc.update("""
                INSERT INTO document (id, project_id, role, object_key, file_name, file_size, request_id, request_hash)
                VALUES (?, ?, 'DRAWING', ?, 'a.dwg', 10, ?, 'seed')""",
                drawing, projectId, "projects/%s/uploads/%s.dwg".formatted(projectId, drawing), UUID.randomUUID());
        rejected(postJson(project + "/analyses", "{\"drawingId\": \"%s\", \"scope\": {\"building\": \"본%s관\"}, \"requestId\": \"%s\"}"
                .formatted(drawing, NUL, UUID.randomUUID())));
        rejected(postJson(project + "/analyses", "{\"drawingId\": \"%s\", \"layerRoles\": {\"DVM%s\": \"REFRIGERANT_PIPE\"}, \"requestId\": \"%s\"}"
                .formatted(drawing, NUL, UUID.randomUUID())));
        assertThat(jdbc.queryForObject("SELECT count(*) FROM analysis WHERE project_id = ?", Integer.class, projectId)).isZero();
    }

    /** 쿠키는 컨트롤러 전 필터에서 읽어 공통 예외 처리를 거치지 않는다. NUL이 든 세션 ID는 쿠키가 없는 것과 같다 */
    @Test
    void sessionCookieWithNul() throws Exception {
        int withoutCookie = mvc.perform(get("/api/auth/me")).andReturn().getResponse().getStatus();
        assertThat(withoutCookie).isLessThan(500);
        // "a", NUL, "b"를 Base64로 바꾼 값
        assertThat(mvc.perform(get("/api/auth/me").cookie(new Cookie("SESSION", "YQBi"))).andReturn().getResponse().getStatus())
                .isEqualTo(withoutCookie);
    }

    private static void rejected(ResultActions result) throws Exception {
        result.andExpect(status().isBadRequest()).andExpect(jsonPath("$.code").value("VALIDATION_FAILED"))
                .andExpect(jsonPath("$.errors[0].field").value("body"));
    }

    private ResultActions postJson(String url, String json) throws Exception {
        return mvc.perform(post(url).contentType(MediaType.APPLICATION_JSON).content(json));
    }

    private static JsonNode body(ResultActions result) throws Exception {
        return JSON.readTree(result.andReturn().getResponse().getContentAsString());
    }
}
