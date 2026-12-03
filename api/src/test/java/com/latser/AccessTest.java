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
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder;
import tools.jackson.databind.json.JsonMapper;

import java.util.UUID;

import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.authentication;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * 프로젝트 소유자 격리(T18). 기본 요청은 시드 사용자이고(TestcontainersConfiguration), 다른 담당자와 검증 담당은
 * 요청마다 바꾼다. 분석과 출력 행은 워커 대신 SQL로 만든다.
 */
@SpringBootTest
@AutoConfigureMockMvc
@Import(TestcontainersConfiguration.class)
class AccessTest {

    static final JsonMapper JSON = JsonMapper.builder().build();

    @Autowired
    MockMvc mvc;

    @Autowired
    JdbcTemplate jdbc;

    LoginUser other;
    LoginUser verifier;
    String project;
    String documentId;
    String analysis;
    String shdExport;
    String csvExport;

    @BeforeEach
    void ownedBySeedUser() throws Exception {
        other = user(Role.USER);
        verifier = user(Role.VERIFIER);
        project = "/api/projects/" + read(post("/api/projects"), "{\"name\": \"격리 시험\"}", "projectId");
        var ticket = JSON.readTree(mvc.perform(post(project + "/uploads").contentType(MediaType.APPLICATION_JSON)
                        .content("{\"fileName\": \"a.dxf\", \"contentType\": \"application/dxf\", \"fileSize\": 2048, \"role\": \"DRAWING\"}"))
                .andExpect(status().isOk()).andReturn().getResponse().getContentAsString());
        SignedPut.put(ticket, 2048);
        String key = ticket.get("objectKey").asString();
        documentId = read(post(project + "/documents"), """
                {"objectKey": "%s", "fileName": "a.dxf", "role": "DRAWING", "requestId": "%s"}""".formatted(key, UUID.randomUUID()),
                "documentId");
        UUID aid = UUID.fromString(read(post(project + "/analyses"),
                "{\"drawingId\": \"%s\", \"requestId\": \"%s\"}".formatted(documentId, UUID.randomUUID()), "analysisId"));
        analysis = "/api/analyses/" + aid;
        UUID graph = UUID.randomUUID();
        jdbc.update("UPDATE analysis SET state = 'REVIEW', stage = 'LAYER_ROLES', attempt_no = 1 WHERE id = ?", aid);
        jdbc.update("INSERT INTO system_graph (id, analysis_id, system_key, graph_json) VALUES (?, ?, 'SKELETON-1', '{}'::jsonb)",
                graph, aid);
        shdExport = "/api/exports/" + read(post(analysis + "/exports"), """
                {"format": "SHD", "systemKey": "SKELETON-1", "reviewVersion": 0, "targetVersion": "1.9.14.0", "requestId": "%s"}"""
                .formatted(UUID.randomUUID()), "exportId");
        UUID csv = UUID.randomUUID();
        jdbc.update("""
                INSERT INTO export_run (id, analysis_id, system_graph_id, review_version, request_id, request_hash, format, state, snapshot_json)
                VALUES (?, ?, ?, 0, ?, 'h', 'CSV', 'QUEUED', '{}'::jsonb)""", csv, aid, graph, UUID.randomUUID());
        csvExport = "/api/exports/" + csv;
    }

    private LoginUser user(Role role) {
        UUID id = UUID.randomUUID();
        String loginId = "t" + id.toString().substring(0, 8);
        jdbc.update("INSERT INTO app_user (id, auth_subject, role) VALUES (?, ?, ?)", id, loginId, role.name());
        return new LoginUser(id, loginId, "", role);
    }

    private String read(MockHttpServletRequestBuilder req, String body, String field) throws Exception {
        String res = mvc.perform(req.contentType(MediaType.APPLICATION_JSON).content(body))
                .andExpect(status().is2xxSuccessful()).andReturn().getResponse().getContentAsString();
        return JSON.readTree(res).get(field).asString();
    }

    private MockHttpServletRequestBuilder as(LoginUser user, MockHttpServletRequestBuilder req) {
        return req.with(authentication(user.authentication()));
    }

    private void forbidden(MockHttpServletRequestBuilder req) throws Exception {
        mvc.perform(req).andExpect(status().isForbidden()).andExpect(jsonPath("$.code").value("FORBIDDEN"));
    }

    @Test
    void otherUserCannotTouchProject() throws Exception {
        forbidden(as(other, post(project + "/uploads")).contentType(MediaType.APPLICATION_JSON)
                .content("{\"fileName\": \"b.dxf\", \"contentType\": \"application/dxf\", \"fileSize\": 1, \"role\": \"DRAWING\"}"));
        forbidden(as(other, post(project + "/documents")).contentType(MediaType.APPLICATION_JSON).content("""
                {"objectKey": "projects/x/uploads/y.dxf", "fileName": "b.dxf", "role": "DRAWING", "requestId": "%s"}"""
                .formatted(UUID.randomUUID())));
        forbidden(as(other, post(project + "/analyses")).contentType(MediaType.APPLICATION_JSON)
                .content("{\"drawingId\": \"%s\", \"requestId\": \"%s\"}".formatted(documentId, UUID.randomUUID())));
        forbidden(as(other, get(analysis)));
        forbidden(as(other, post(analysis + "/exports")).contentType(MediaType.APPLICATION_JSON).content("""
                {"format": "SHD", "systemKey": "SKELETON-1", "reviewVersion": 0, "targetVersion": "1.9.14.0", "requestId": "%s"}"""
                .formatted(UUID.randomUUID())));
        forbidden(as(other, get(shdExport)));
        // 아직 만들지 않은 형식(501)이라도 남의 분석이면 403이 먼저다
        forbidden(as(other, post(analysis + "/exports")).contentType(MediaType.APPLICATION_JSON).content("""
                {"format": "CSV", "systemKey": "SKELETON-1", "reviewVersion": 0, "requestId": "%s"}"""
                .formatted(UUID.randomUUID())));
    }

    @Test
    void missingResourcesStay404() throws Exception {
        mvc.perform(as(other, get("/api/analyses/" + UUID.randomUUID()))).andExpect(status().isNotFound());
        mvc.perform(as(other, get("/api/exports/" + UUID.randomUUID()))).andExpect(status().isNotFound());
    }

    @Test
    void verifierReadsOtherUsersShdButNotCsv() throws Exception {
        mvc.perform(as(verifier, get(shdExport))).andExpect(status().isOk()).andExpect(jsonPath("$.format").value("SHD"));
        forbidden(as(verifier, get(csvExport)));
        forbidden(as(verifier, get(analysis)));
        mvc.perform(get(csvExport)).andExpect(status().isOk());   // 소유자는 본다
    }

    @Test
    void ownerGetsNotImplementedForCsvExport() throws Exception {
        // 소유자 확인을 통과한 뒤에야 아직 만들지 않은 형식이라 501이 된다
        mvc.perform(post(analysis + "/exports").contentType(MediaType.APPLICATION_JSON).content("""
                        {"format": "CSV", "systemKey": "SKELETON-1", "reviewVersion": 0, "requestId": "%s"}"""
                        .formatted(UUID.randomUUID())))
                .andExpect(status().isNotImplemented());
    }
}
