package com.latser.contract;

import com.latser.auth.LoginUser;
import com.latser.auth.Role;
import org.springframework.test.web.servlet.request.MockMvcRequestBuilders;
import java.util.UUID;
import com.latser.common.Examples;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.TestInstance;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.context.annotation.Import;
import com.latser.TestcontainersConfiguration;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.http.HttpMethod;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder;
import tools.jackson.databind.node.ObjectNode;

import static org.hamcrest.Matchers.hasItem;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.authentication;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/** 잘못된 요청은 껍데기(501)보다 검증이 먼저 돌아 400 VALIDATION_FAILED를 돌려준다. */
@SpringBootTest
@Import(TestcontainersConfiguration.class)
@AutoConfigureMockMvc
@TestInstance(TestInstance.Lifecycle.PER_CLASS)
class ValidationTest {

    static final String PROJECT = "/api/projects/" + Examples.PROJECT_ID;
    static final String ANALYSIS = "/api/analyses/" + Examples.ANALYSIS_ID;
    static final String EXPORT = "/api/exports/" + Examples.EXPORT_ID;

    @Autowired
    MockMvc mvc;

    SpecExamples examples;

    @BeforeAll
    void load() throws Exception {
        examples = SpecExamples.load(mvc);
    }

    @Test
    void a01NameMissing() throws Exception {
        ObjectNode body = examples.body("CreateProjectRequest");
        body.remove("name");
        expectInvalid(HttpMethod.POST, "/api/projects", body, "name");
    }

    @Test
    void a10LimitZero() throws Exception {
        expectInvalid(HttpMethod.GET, "/api/projects?limit=0", null, "limit");
    }

    @Test
    void a02aFileSizeZero() throws Exception {
        ObjectNode body = examples.body("CreateUploadRequest");
        body.put("fileSize", 0);
        expectInvalid(HttpMethod.POST, PROJECT + "/uploads", body, "fileSize");
    }

    @Test
    void a02RequestIdMissing() throws Exception {
        ObjectNode body = examples.body("CreateDocumentRequest");
        body.remove("requestId");
        expectInvalid(HttpMethod.POST, PROJECT + "/documents", body, "requestId");
    }

    @Test
    void a03FloorCountAndScaleZero() throws Exception {
        ObjectNode body = examples.body("CreateAnalysisRequest");
        body.put("floorCount", 0);
        body.put("scale", 0);
        expectInvalid(HttpMethod.POST, PROJECT + "/analyses", body, "floorCount");
        expectInvalid(HttpMethod.POST, PROJECT + "/analyses", body, "scale");
    }

    @Test
    void a04LimitZero() throws Exception {
        expectInvalid(HttpMethod.GET, ANALYSIS + "?limit=0", null, "limit");
    }

    @Test
    void a05ItemsEmpty() throws Exception {
        ObjectNode body = examples.body("SaveReviewsRequest");
        body.putArray("items");
        expectInvalid(HttpMethod.PATCH, ANALYSIS + "/reviews", body, "items");
    }

    @Test
    void a05EditWithoutValue() throws Exception {
        ObjectNode body = examples.body("SaveReviewsRequest");
        ObjectNode item = (ObjectNode) body.path("items").get(0);
        item.put("action", "EDIT");
        item.putNull("value");
        expectInvalid(HttpMethod.PATCH, ANALYSIS + "/reviews", body, "items[0].value");
    }

    @Test
    void a06ShdWithoutTargetVersion() throws Exception {
        ObjectNode body = examples.body("CreateExportRequest");
        body.put("format", "SHD");
        body.putNull("targetVersion");
        expectInvalid(HttpMethod.POST, ANALYSIS + "/exports", body, "targetVersion");
    }

    @Test
    void a08BadSha256() throws Exception {
        ObjectNode body = examples.body("CreateLatsCheckRequest");
        body.put("sha256", "ABC");
        expectInvalid(HttpMethod.POST, EXPORT + "/lats-checks", body, "sha256");
    }

    @Test
    void a03NullInsideListAndMap() throws Exception {
        ObjectNode list = examples.body("CreateAnalysisRequest");
        list.putArray("documentIds").addNull();
        expectInvalid(HttpMethod.POST, PROJECT + "/analyses", list, null);

        ObjectNode map = examples.body("CreateAnalysisRequest");
        map.putObject("layerRoles").putNull("DVM_PIPE");
        expectInvalid(HttpMethod.POST, PROJECT + "/analyses", map, null);
    }

    @Test
    void a05NullItem() throws Exception {
        ObjectNode body = examples.body("SaveReviewsRequest");
        body.putArray("items").addNull();
        expectInvalid(HttpMethod.PATCH, ANALYSIS + "/reviews", body, null);
    }

    @Test
    void a05ValueMissingSubtypeField() throws Exception {
        ObjectNode body = examples.body("SaveReviewsRequest");
        ObjectNode item = (ObjectNode) body.path("items").get(0);
        item.put("action", "EDIT");
        item.putObject("value").put("valueType", "SEGMENT_LENGTH");
        expectInvalid(HttpMethod.PATCH, ANALYSIS + "/reviews", body, "items[0].value.lengthKind");
    }

    @Test
    void a05HoldWithValue() throws Exception {
        ObjectNode body = examples.body("SaveReviewsRequest");
        ObjectNode item = (ObjectNode) body.path("items").get(0);
        item.put("action", "HOLD");
        item.putObject("value").put("valueType", "SEGMENT_HEIGHT").put("heightDiffM", 3.6);
        expectInvalid(HttpMethod.PATCH, ANALYSIS + "/reviews", body, "items[0].value");
    }

    @Test
    void a02aNumberForEnumAndFractionForInteger() throws Exception {
        ObjectNode role = examples.body("CreateUploadRequest");
        role.put("role", 0);
        expectInvalid(HttpMethod.POST, PROJECT + "/uploads", role, null);

        ObjectNode size = examples.body("CreateUploadRequest");
        size.put("fileSize", 1.5);
        expectInvalid(HttpMethod.POST, PROJECT + "/uploads", size, null);
    }

    @Test
    void scalarsAreNotCoerced() throws Exception {
        ObjectNode role = examples.body("CreateUploadRequest");
        role.put("role", "0");
        expectInvalid(HttpMethod.POST, PROJECT + "/uploads", role, null);

        for (var value : new tools.jackson.databind.JsonNode[] {
                SpecExamples.JSON.getNodeFactory().numberNode(1), SpecExamples.JSON.getNodeFactory().stringNode("true")}) {
            ObjectNode ai = examples.body("CreateProjectRequest");
            ai.set("aiEnabled", value);
            expectInvalid(HttpMethod.POST, "/api/projects", ai, null);
        }

        ObjectNode name = examples.body("CreateProjectRequest");
        name.put("name", 42);
        expectInvalid(HttpMethod.POST, "/api/projects", name, null);
    }

    /** 형변환을 막아도 소수 필드의 정수와 charset이 붙은 JSON은 정상 요청이다. 검증을 통과하면 예시 프로젝트가 없어 404가 나온다 */
    @Test
    void integerForDecimalAndJsonWithCharsetAreAccepted() throws Exception {
        ObjectNode body = examples.body("CreateAnalysisRequest");
        body.put("floorHeightM", 3).put("scale", 100);
        mvc.perform(request(HttpMethod.POST, PROJECT + "/analyses").contentType("application/json;charset=UTF-8").content(body.toString()))
                .andExpect(status().isNotFound());
    }

    @Test
    void emptyStringsAreRejected() throws Exception {
        ObjectNode ai = examples.body("CreateProjectRequest");
        ai.put("aiEnabled", "");
        expectInvalid(HttpMethod.POST, "/api/projects", ai, null);

        ObjectNode floor = examples.body("CreateAnalysisRequest");
        floor.put("floorCount", "");
        expectInvalid(HttpMethod.POST, PROJECT + "/analyses", floor, null);

        ObjectNode unit = examples.body("CreateAnalysisRequest");
        unit.put("unit", "");
        expectInvalid(HttpMethod.POST, PROJECT + "/analyses", unit, null);

        ObjectNode date = examples.body("SaveReviewsRequest");
        ((ObjectNode) date.path("items").get(0)).putObject("manualEvidence").put("note", "실측").put("measuredAt", "");
        expectInvalid(HttpMethod.PATCH, ANALYSIS + "/reviews", date, null);
    }

    /** oneOf의 모든 분기가 정상 요청으로 통과하는지 본다. 검증을 통과하면 없는 분석이라 404가 나온다 */
    @Test
    void everyBranchOfPolymorphicRequestsIsAccepted() throws Exception {
        for (String action : new String[] {"CONFIRM", "HOLD"}) {
            ObjectNode body = examples.body("SaveReviewsRequest");
            ObjectNode item = (ObjectNode) body.path("items").get(0);
            item.put("action", action);
            if (action.equals("HOLD")) {
                item.remove("value");
            }
            mvc.perform(request(HttpMethod.PATCH, ANALYSIS + "/reviews").contentType(MediaType.APPLICATION_JSON).content(body.toString()))
                    .andExpect(status().isNotFound());
        }
        for (String format : new String[] {"CSV", "PDF"}) {
            ObjectNode body = examples.body("CreateExportRequest");
            body.put("format", format);
            body.remove("targetVersion");
            // 본문 검사(400)를 통과한 뒤 소유자 확인에서 없는 분석이라 404가 된다
            mvc.perform(request(HttpMethod.POST, ANALYSIS + "/exports").contentType(MediaType.APPLICATION_JSON).content(body.toString()))
                    .andExpect(status().isNotFound());
        }
        ObjectNode upper = examples.body("CreateLatsCheckRequest");
        upper.put("sha256", upper.path("sha256").asString().toUpperCase());
        mvc.perform(request(HttpMethod.POST, EXPORT + "/lats-checks").contentType(MediaType.APPLICATION_JSON).content(upper.toString()))
                .andExpect(status().isNotFound());
    }

    @Test
    void missingOrUnknownDiscriminatorIsInvalid() throws Exception {
        ObjectNode noAction = examples.body("SaveReviewsRequest");
        ((ObjectNode) noAction.path("items").get(0)).remove("action");
        expectInvalid(HttpMethod.PATCH, ANALYSIS + "/reviews", noAction, null);

        ObjectNode badFormat = examples.body("CreateExportRequest");
        badFormat.put("format", "XLSX");
        expectInvalid(HttpMethod.POST, ANALYSIS + "/exports", badFormat, null);

        ObjectNode badValue = examples.body("SaveReviewsRequest");
        ((ObjectNode) badValue.path("items").get(0).path("value")).put("valueType", "UNKNOWN");
        expectInvalid(HttpMethod.PATCH, ANALYSIS + "/reviews", badValue, null);
    }

    @Test
    void a08ChecksWithoutExtraIsAccepted() throws Exception {
        ObjectNode body = examples.body("CreateLatsCheckRequest");
        ((ObjectNode) body.get("checks")).remove("extra");
        // 본문 검사(400)를 통과해 없는 출력이라 404가 된다
        mvc.perform(request(HttpMethod.POST, EXPORT + "/lats-checks").contentType(MediaType.APPLICATION_JSON).content(body.toString()))
                .andExpect(status().isNotFound());

        ((ObjectNode) body.get("checks")).remove("systemCheck");
        expectInvalid(HttpMethod.POST, EXPORT + "/lats-checks", body, "checks.systemCheck");
    }

    @Test
    void a02aExtensionMustMatchRole() throws Exception {
        ObjectNode upload = examples.body("CreateUploadRequest");
        upload.put("role", "DRAWING").put("fileName", "book.xls");
        expectUnsupportedFile(PROJECT + "/uploads", upload);
        // A02는 소유자 확인과 재전송 판정 뒤에 확장자를 보므로 UploadTest가 자기 프로젝트로 확인한다

        // 대문자 확장자는 받는다. 검증을 통과하면 예시 프로젝트가 없어 404가 나온다
        ObjectNode upper = examples.body("CreateUploadRequest");
        upper.put("role", "DRAWING").put("fileName", "PLAN.DWG");
        mvc.perform(request(HttpMethod.POST, PROJECT + "/uploads").contentType(MediaType.APPLICATION_JSON).content(upper.toString()))
                .andExpect(status().isNotFound());
    }

    @Test
    void nonJsonBodyIsProblem415() throws Exception {
        mvc.perform(request(HttpMethod.POST, PROJECT + "/uploads").contentType(MediaType.TEXT_PLAIN).content("x"))
                .andExpect(status().isUnsupportedMediaType())
                .andExpect(content().contentTypeCompatibleWith(MediaType.APPLICATION_PROBLEM_JSON))
                .andExpect(jsonPath("$.code").value("UNSUPPORTED_CONTENT_TYPE"));
        // JSON 계열이어도 application/json이 아니면 받지 않는다
        String body = examples.body("CreateProjectRequest").toString();
        mvc.perform(request(HttpMethod.POST, "/api/projects").contentType("application/vnd.latser+json").content(body))
                .andExpect(status().isUnsupportedMediaType())
                .andExpect(jsonPath("$.code").value("UNSUPPORTED_CONTENT_TYPE"));
    }

    @Test
    void malformedPathIdIsNotFound() throws Exception {
        for (String id : new String[] {"not-a-uuid", "1-1-1-1-1"}) {
            mvc.perform(request(HttpMethod.GET, "/api/exports/" + id))
                    .andExpect(status().isNotFound())
                    .andExpect(jsonPath("$.code").value("NOT_FOUND"));
        }
    }

    private void expectUnsupportedFile(String url, ObjectNode body) throws Exception {
        mvc.perform(request(HttpMethod.POST, url).contentType(MediaType.APPLICATION_JSON).content(body.toString()))
                .andExpect(status().isUnsupportedMediaType())
                .andExpect(content().contentTypeCompatibleWith(MediaType.APPLICATION_PROBLEM_JSON))
                .andExpect(jsonPath("$.code").value("UNSUPPORTED_MEDIA_TYPE"))
                .andExpect(jsonPath("$.allowedExtensions[0]").value("dwg"))
                .andExpect(jsonPath("$.allowedExtensions[1]").value("dxf"));
    }

    static final LoginUser VERIFIER = new LoginUser(UUID.randomUUID(), "verifier", "검증 담당", Role.VERIFIER);

    /** A08은 검증 담당만 부를 수 있다. 나머지 요청은 기본 사용자(TestcontainersConfiguration)로 보낸다. */
    private static MockHttpServletRequestBuilder request(HttpMethod method, String url) {
        MockHttpServletRequestBuilder req = MockMvcRequestBuilders.request(method, url);
        return url.contains("/lats-checks") ? req.with(authentication(VERIFIER.authentication())) : req;
    }

    /** field가 null이면 오류 필드 이름은 보지 않는다(컬렉션 원소 경로 표기는 검증기마다 다르다). */
    private void expectInvalid(HttpMethod method, String url, ObjectNode body, String field) throws Exception {
        MockHttpServletRequestBuilder req = request(method, url);
        if (body != null) {
            req.contentType(MediaType.APPLICATION_JSON).content(body.toString());
        }
        var result = mvc.perform(req)
                .andExpect(status().isBadRequest())
                .andExpect(content().contentTypeCompatibleWith(MediaType.APPLICATION_PROBLEM_JSON))
                .andExpect(jsonPath("$.code").value("VALIDATION_FAILED"));
        if (field != null) {
            result.andExpect(jsonPath("$.errors[*].field", hasItem(field)));
        }
    }
}
