package com.latser;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.context.annotation.Import;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.ResultActions;

import software.amazon.awssdk.core.sync.RequestBody;
import software.amazon.awssdk.services.s3.S3Client;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;

/** A02A 서명 조건과 A02 업로드 확인. 시험 MinIO에 실제로 올린다 */
@SpringBootTest
@AutoConfigureMockMvc
@Import(TestcontainersConfiguration.class)
class UploadTest {

    static final JsonMapper JSON = JsonMapper.builder().build();
    static final String XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet";

    @Autowired
    MockMvc mvc;

    @Autowired
    JdbcTemplate jdbc;

    @Value("${s3.endpoint}")
    String s3Endpoint;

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

    @Test
    void registeredSizeIsUploadedSize() throws Exception {
        JsonNode ticket = body(upload("a.dxf", "DRAWING", 1234, null));
        SignedPut.put(ticket, 1234);
        String doc = body(register(ticket.get("objectKey").asString(), "a.dxf", "DRAWING", UUID.randomUUID(), null)
                .andExpect(status().isCreated())).get("documentId").asString();
        assertThat(jdbc.queryForObject("SELECT file_size FROM document WHERE id = ?", Long.class, UUID.fromString(doc))).isEqualTo(1234L);
    }

    @Test
    void notUploadedOrEmptyIsBadObjectKey() throws Exception {
        String key = body(upload("a.dxf", "DRAWING", 10, null)).get("objectKey").asString();
        expectBadKey(register(key, "a.dxf", "DRAWING", UUID.randomUUID(), null));

        try (S3Client s3 = TestcontainersConfiguration.s3Client(s3Endpoint)) {
            s3.putObject(b -> b.bucket(TestcontainersConfiguration.BUCKET).key(key), RequestBody.empty());
        }
        expectBadKey(register(key, "a.dxf", "DRAWING", UUID.randomUUID(), null));
        assertThat(jdbc.queryForObject("SELECT count(*) FROM document WHERE object_key = ?", Integer.class, key)).isZero();
    }

    @Test
    void keyMustBeIssuedShapeWithSameExtension() throws Exception {
        String prefix = project.substring("/api/".length()) + "/uploads/";
        String uuid = UUID.randomUUID().toString();
        // 객체를 실제로 넣어 둔다. 모양 검사가 빠지면 HeadObject를 통과해 201이 된다
        try (S3Client s3 = TestcontainersConfiguration.s3Client(s3Endpoint)) {
            for (String key : new String[] {prefix + "a/" + uuid + ".dxf", prefix + uuid.toUpperCase(Locale.ROOT) + ".dxf",
                    prefix + uuid + ".DXF", prefix + uuid}) {
                s3.putObject(b -> b.bucket(TestcontainersConfiguration.BUCKET).key(key), RequestBody.fromBytes(new byte[10]));
                expectBadKey(register(key, "a.dxf", "DRAWING", UUID.randomUUID(), null));
            }
        }
        // 같은 역할 안에서도 PDF로 받은 키를 XLSX 이름으로 등록하지 못한다
        JsonNode ticket = body(upload("내역.pdf", "BOQ", 10, null));
        SignedPut.put(ticket, 10);
        expectBadKey(register(ticket.get("objectKey").asString(), "내역.xlsx", "BOQ", UUID.randomUUID(), null));
    }

    @Test
    void upperCaseFileNameMatchesLowerCaseKey() throws Exception {
        JsonNode ticket = body(upload("도면.DWG", "DRAWING", 10, null));
        assertThat(ticket.get("objectKey").asString()).endsWith(".dwg");
        SignedPut.put(ticket, 10);
        register(ticket.get("objectKey").asString(), "도면.DWG", "DRAWING", UUID.randomUUID(), null).andExpect(status().isCreated());
    }

    @Test
    void extensionOutsideRoleIs415() throws Exception {
        String key = project.substring("/api/".length()) + "/uploads/" + UUID.randomUUID() + ".xls";
        register(key, "book.xls", "DRAWING", UUID.randomUUID(), null)
                .andExpect(status().isUnsupportedMediaType())
                .andExpect(jsonPath("$.code").value("UNSUPPORTED_MEDIA_TYPE"))
                .andExpect(jsonPath("$.allowedExtensions[0]").value("dwg"));
    }

    @Test
    void replaySameBodyIsSameDocumentOtherBodyIs409() throws Exception {
        JsonNode ticket = body(upload("a.dxf", "DRAWING", 10, null));
        SignedPut.put(ticket, 10);
        String key = ticket.get("objectKey").asString();
        UUID requestId = UUID.randomUUID();
        String doc = body(register(key, "a.dxf", "DRAWING", requestId, "1차")).get("documentId").asString();
        register(key, "a.dxf", "DRAWING", requestId, "1차").andExpect(status().isCreated())
                .andExpect(jsonPath("$.documentId").value(doc));
        expectConflict(register(key, "a.dxf", "DRAWING", requestId, "2차"));
        // 재전송 판정이 확장자 검사보다 먼저다
        expectConflict(register(key, "book.xls", "DRAWING", requestId, "1차"));
    }

    @Test
    void sameRequestIdAtOnceWithOtherBodiesGives201And409() throws Exception {
        for (int round = 0; round < 20; round++) {
            JsonNode ticket = body(upload("a.dxf", "DRAWING", 10, null));
            SignedPut.put(ticket, 10);
            String key = ticket.get("objectKey").asString();
            UUID requestId = UUID.randomUUID();
            CountDownLatch start = new CountDownLatch(1);
            List<Future<Integer>> results = new ArrayList<>();
            try (ExecutorService pool = Executors.newFixedThreadPool(2)) {
                for (String label : new String[] {"가", "나"}) {
                    results.add(pool.submit(() -> {
                        start.await();
                        return register(key, "a.dxf", "DRAWING", requestId, label).andReturn().getResponse().getStatus();
                    }));
                }
                start.countDown();
                List<Integer> statuses = new ArrayList<>();
                for (Future<Integer> r : results) {
                    statuses.add(r.get());
                }
                assertThat(statuses).as("round " + round).containsExactlyInAnyOrder(201, 409);
            }
            assertThat(jdbc.queryForObject("SELECT count(*) FROM document WHERE request_id = ?", Integer.class, requestId)).isOne();
        }
    }

    private ResultActions upload(String fileName, String role, long size, String contentType) throws Exception {
        return postJson(project + "/uploads", """
                {"fileName": "%s", "contentType": "%s", "fileSize": %d, "role": "%s"}"""
                .formatted(fileName, contentType == null ? "application/octet-stream" : contentType, size, role));
    }

    private ResultActions register(String key, String fileName, String role, UUID requestId, String revision) throws Exception {
        return postJson(project + "/documents", """
                {"objectKey": "%s", "fileName": "%s", "role": "%s", "revisionLabel": %s, "requestId": "%s"}"""
                .formatted(key, fileName, role, revision == null ? "null" : "\"" + revision + "\"", requestId));
    }

    private static void expectBadKey(ResultActions result) throws Exception {
        result.andExpect(status().isBadRequest()).andExpect(jsonPath("$.errors[0].field").value("objectKey"));
    }

    private static void expectConflict(ResultActions result) throws Exception {
        result.andExpect(status().isConflict()).andExpect(jsonPath("$.code").value("IDEMPOTENCY_CONFLICT"));
    }

    private ResultActions postJson(String url, String json) throws Exception {
        return mvc.perform(post(url).contentType(MediaType.APPLICATION_JSON).content(json));
    }

    private static JsonNode body(ResultActions result) throws Exception {
        return JSON.readTree(result.andReturn().getResponse().getContentAsString());
    }
}
