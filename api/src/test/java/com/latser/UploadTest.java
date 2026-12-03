package com.latser;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.Instant;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.context.annotation.Import;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.ResultActions;

import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;

/** A02A 서명 조건. 시험 MinIO에 실제로 올린다 */
@SpringBootTest
@AutoConfigureMockMvc
@Import(TestcontainersConfiguration.class)
class UploadTest {

    static final JsonMapper JSON = JsonMapper.builder().build();
    static final String XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet";

    @Autowired
    MockMvc mvc;

    String project;

    @BeforeEach
    void newProject() throws Exception {
        project = "/api/projects/" + body(postJson("/api/projects", "{\"name\": \"업로드 시험\"}")).get("projectId").asString();
    }

    @Test
    void contentTypeComesFromExtensionNotRequest() throws Exception {
        String[][] cases = {
                {"내역.pdf", "BOQ", "application/pdf"}, {"내역.xlsx", "BOQ", XLSX},
                {"a.dwg", "DRAWING", "application/octet-stream"}, {"a.dxf", "DRAWING", "application/octet-stream"},
                {"시방.hwp", "SPEC", "application/octet-stream"}, {"공고.hwpx", "NOTICE", "application/octet-stream"}};
        for (String[] c : cases) {
            Instant before = Instant.now();
            JsonNode ticket = body(upload(c[0], c[1], 100, "text/plain").andExpect(status().isOk()));
            assertThat(ticket.get("headers").properties()).hasSize(1);
            assertThat(ticket.get("headers").get("Content-Type").asString()).as(c[0]).isEqualTo(c[2]);
            String query = URLDecoder.decode(ticket.get("uploadUrl").asString().split("\\?", 2)[1], StandardCharsets.UTF_8);
            assertThat(query).contains("X-Amz-SignedHeaders=content-length;content-type;host")
                    .doesNotContainIgnoringCase("checksum");
            Instant expires = Instant.parse(ticket.get("expiresAt").asString());
            assertThat(Duration.between(before, expires)).isBetween(Duration.ofMinutes(15).minusSeconds(5), Duration.ofMinutes(15).plusSeconds(5));
        }
    }

    @Test
    void sizeLimitIs50MiB() throws Exception {
        // 상수를 쓰지 않고 승인한 값(50 MiB)을 그대로 적는다
        upload("a.dwg", "DRAWING", 52_428_800, null).andExpect(status().isOk());
        upload("a.dwg", "DRAWING", 52_428_801, null).andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.errors[0].field").value("fileSize"));
    }

    @Test
    void signedPutRejectsOtherSizeOrType() throws Exception {
        JsonNode ticket = body(upload("내역.pdf", "BOQ", 100, null));
        assertThat(SignedPut.put(ticket, new byte[101], null)).isEqualTo(403);
        assertThat(SignedPut.put(ticket, new byte[99], null)).isEqualTo(403);
        assertThat(SignedPut.put(ticket, new byte[100], "application/octet-stream")).isEqualTo(403);
        assertThat(SignedPut.put(ticket, new byte[100], null)).isEqualTo(200);
    }

    private ResultActions upload(String fileName, String role, long size, String contentType) throws Exception {
        return postJson(project + "/uploads", """
                {"fileName": "%s", "contentType": "%s", "fileSize": %d, "role": "%s"}"""
                .formatted(fileName, contentType == null ? "application/octet-stream" : contentType, size, role));
    }

    private ResultActions postJson(String url, String json) throws Exception {
        return mvc.perform(post(url).contentType(MediaType.APPLICATION_JSON).content(json));
    }

    private static JsonNode body(ResultActions result) throws Exception {
        return JSON.readTree(result.andReturn().getResponse().getContentAsString());
    }
}
