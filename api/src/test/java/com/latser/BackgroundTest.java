package com.latser;

import com.latser.auth.LoginUser;
import com.latser.auth.Role;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.context.annotation.Import;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.test.web.servlet.MockMvc;
import software.amazon.awssdk.core.sync.RequestBody;
import software.amazon.awssdk.services.s3.S3Client;
import tools.jackson.databind.json.JsonMapper;

import java.util.List;
import java.util.UUID;

import static org.hamcrest.Matchers.contains;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.authentication;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/** A04A 미리보기 배경과 A04 hasBackground. 분석 결과는 SQL로, 배경 파일은 시험 MinIO에 워커 형식 그대로 넣는다 */
@SpringBootTest
@AutoConfigureMockMvc
@Import(TestcontainersConfiguration.class)
class BackgroundTest {

    static final JsonMapper JSON = JsonMapper.builder().build();

    static final String FILE = """
            {"bounds":{"minX":0.0,"minY":-1000.0,"maxX":5000.0,"maxY":200.0},
             "polylines":[{"points":[[0.0,0.0],[5000.0,0.0]]}],
             "rooms":[{"text":"회의실","x":100.0,"y":200.0}],"simplifiedToleranceMm":20.0}""";

    @Autowired
    MockMvc mvc;

    @Autowired
    JdbcTemplate jdbc;

    @Value("${s3.endpoint}")
    String s3Endpoint;

    UUID projectId;
    UUID drawingId;

    @BeforeEach
    void setupProject() throws Exception {
        String body = mvc.perform(post("/api/projects")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"name\": \"배경 시험\"}"))
                .andExpect(status().isCreated())
                .andReturn().getResponse().getContentAsString();
        projectId = UUID.fromString(JSON.readTree(body).get("projectId").asString());
        drawingId = UUID.randomUUID();
        jdbc.update("""
                INSERT INTO document (id, project_id, role, object_key, file_name, file_size, request_id, request_hash)
                VALUES (?, ?, 'DRAWING', ?, 'a.dxf', 10, ?, 'h')""",
                drawingId, projectId, "projects/%s/uploads/%s.dxf".formatted(projectId, drawingId), UUID.randomUUID());
    }

    @Test
    void previewHasBackgroundFollowsTopologyMeta() throws Exception {
        UUID none = insertAnalysis("REVIEW", null);
        UUID off = insertAnalysis("REVIEW", "{\"unmatchedLinkHints\": 0, \"background\": false}");
        UUID flag = insertAnalysis("REVIEW", "{\"unmatchedLinkHints\": 0, \"background\": true}");
        UUID foreign = insertAnalysis("REVIEW", "{\"background\": \"analyses/other/background-1.json\"}");
        UUID on = insertAnalysis("REVIEW", "{\"unmatchedLinkHints\": 0, \"background\": \"analyses/{ID}/background-1.json\"}");
        for (UUID id : List.of(none, off, flag, foreign, on)) {
            jdbc.update("INSERT INTO system_graph (id, analysis_id, system_key, graph_json) VALUES (?, ?, 'ODU-1', ?::jsonb)",
                    UUID.randomUUID(), id, "{\"mmPerUnit\": 1.0, \"pipes\": [{\"points\": [[0.0, 0.0], [1.0, 1.0]]}]}");
        }
        mvc.perform(get("/api/analyses/{id}?systemKey=ODU-1", none)).andExpect(jsonPath("$.preview.hasBackground").value(false));
        for (UUID id : List.of(off, flag, foreign)) {       // 키 문자열이 아니거나 다른 분석의 키는 배경이 아니다
            mvc.perform(get("/api/analyses/{id}?systemKey=ODU-1", id)).andExpect(jsonPath("$.preview.hasBackground").value(false));
        }
        mvc.perform(get("/api/analyses/{id}?systemKey=ODU-1", on)).andExpect(jsonPath("$.preview.hasBackground").value(true));
    }

    @Test
    void backgroundChecksOwnerThenStateThenFlagThenObject() throws Exception {
        UUID queued = insertAnalysis("QUEUED", null);
        UUID noFlag = insertAnalysis("REVIEW", "{\"unmatchedLinkHints\": 0}");
        UUID noObject = insertAnalysis("REVIEW", "{\"background\": \"analyses/{ID}/background-1.json\"}");

        mvc.perform(get("/api/analyses/{id}/background", UUID.randomUUID()))
                .andExpect(status().isNotFound()).andExpect(jsonPath("$.code").value("NOT_FOUND"));
        var stranger = new UsernamePasswordAuthenticationToken(
                new LoginUser(UUID.randomUUID(), "other", "타인", Role.USER), null, List.of(new SimpleGrantedAuthority("ROLE_USER")));
        mvc.perform(get("/api/analyses/{id}/background", queued).with(authentication(stranger)))
                .andExpect(status().isForbidden()).andExpect(jsonPath("$.code").value("FORBIDDEN"));
        mvc.perform(get("/api/analyses/{id}/background", queued))
                .andExpect(status().isConflict()).andExpect(jsonPath("$.code").value("ANALYSIS_NOT_READY"))
                .andExpect(jsonPath("$.currentState").value("QUEUED"));
        mvc.perform(get("/api/analyses/{id}/background", noFlag))
                .andExpect(status().isNotFound()).andExpect(jsonPath("$.code").value("BACKGROUND_NOT_FOUND"));
        mvc.perform(get("/api/analyses/{id}/background", noObject))
                .andExpect(status().isNotFound()).andExpect(jsonPath("$.code").value("BACKGROUND_NOT_FOUND"));
    }

    @Test
    void backgroundIsReadFromObjectInWorkerFormatAndCached() throws Exception {
        UUID id = insertAnalysis("REVIEW", "{\"background\": \"analyses/{ID}/background-2.json\"}");
        try (S3Client s3 = TestcontainersConfiguration.s3Client(s3Endpoint)) {
            s3.putObject(b -> b.bucket(TestcontainersConfiguration.BUCKET).key("analyses/%s/background-2.json".formatted(id)),
                    RequestBody.fromString(FILE));
        }
        mvc.perform(get("/api/analyses/{id}/background", id))
                .andExpect(status().isOk())
                .andExpect(header().string("Cache-Control", "max-age=3600, private"))
                .andExpect(jsonPath("$.bounds.minY").value(-1000.0))
                .andExpect(jsonPath("$.polylines[0].points[1]", contains(5000.0, 0.0)))
                .andExpect(jsonPath("$.rooms[0].text").value("회의실"))
                .andExpect(jsonPath("$.rooms[0].x").value(100.0))
                .andExpect(jsonPath("$.simplifiedToleranceMm").value(20.0));
    }

    private UUID insertAnalysis(String state, String topologyMetaJson) {
        UUID id = UUID.randomUUID();
        String meta = topologyMetaJson == null ? null : topologyMetaJson.replace("{ID}", id.toString());
        String inputJson = """
                {"drawingId": "%s", "documentIds": [], "scope": {"building": null, "floors": null},
                 "unit": null, "scale": null, "pipingMode": "NEW_ROUTE", "floorCount": null,
                 "floorHeightM": null, "layerRoles": {"PIPE": "REFRIGERANT_PIPE"}}""".formatted(drawingId);
        jdbc.update("""
                INSERT INTO analysis (id, project_id, drawing_id, input_json, request_id, request_hash, state, topology_meta_json)
                VALUES (?, ?, ?, ?::jsonb, ?, 'h', ?, ?::jsonb)""",
                id, projectId, drawingId, inputJson, UUID.randomUUID(), state, meta);
        return id;
    }
}
