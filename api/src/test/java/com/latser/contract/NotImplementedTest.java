package com.latser.contract;

import com.latser.common.Examples;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.TestInstance;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.Arguments;
import org.junit.jupiter.params.provider.MethodSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.context.annotation.Import;
import com.latser.TestcontainersConfiguration;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.http.HttpMethod;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder;

import java.util.stream.Stream;

import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.request;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/** 계약만 있는 엔드포인트는 올바른 예시 요청에 501 NOT_IMPLEMENTED를 돌려준다. */
@SpringBootTest
@Import(TestcontainersConfiguration.class)
@AutoConfigureMockMvc
@TestInstance(TestInstance.Lifecycle.PER_CLASS)
class NotImplementedTest {

    @Autowired
    MockMvc mvc;

    SpecExamples examples;

    @BeforeAll
    void load() throws Exception {
        examples = SpecExamples.load(mvc);
    }

    Stream<Arguments> endpoints() {
        String project = "/api/projects/" + Examples.PROJECT_ID;
        String analysis = "/api/analyses/" + Examples.ANALYSIS_ID;
        String export = "/api/exports/" + Examples.EXPORT_ID;
        return Stream.of(
                Arguments.of("A01", HttpMethod.POST, "/api/projects", "CreateProjectRequest"),
                Arguments.of("A10", HttpMethod.GET, "/api/projects", null),
                Arguments.of("A11", HttpMethod.GET, project, null),
                Arguments.of("A02A", HttpMethod.POST, project + "/uploads", "CreateUploadRequest"),
                Arguments.of("A02", HttpMethod.POST, project + "/documents", "CreateDocumentRequest"),
                Arguments.of("A03", HttpMethod.POST, project + "/analyses", "CreateAnalysisRequest"),
                Arguments.of("A04", HttpMethod.GET, analysis + "?systemKey=" + Examples.SYSTEM_KEY, null),
                Arguments.of("A04A", HttpMethod.GET, analysis + "/background", null),
                Arguments.of("A05", HttpMethod.PATCH, analysis + "/reviews", "SaveReviewsRequest"),
                Arguments.of("A06", HttpMethod.POST, analysis + "/exports", "CreateExportRequest"),
                Arguments.of("A07", HttpMethod.GET, export, null),
                Arguments.of("A08", HttpMethod.POST, export + "/lats-checks", "CreateLatsCheckRequest"));
    }

    @ParameterizedTest(name = "{0}")
    @MethodSource("endpoints")
    void returnsNotImplemented(String id, HttpMethod method, String url, String bodySchema) throws Exception {
        MockHttpServletRequestBuilder req = request(method, url);
        if (bodySchema != null) {
            req.contentType(MediaType.APPLICATION_JSON).content(examples.body(bodySchema).toString());
        }
        mvc.perform(req)
                .andExpect(status().isNotImplemented())
                .andExpect(content().contentTypeCompatibleWith(MediaType.APPLICATION_PROBLEM_JSON))
                .andExpect(jsonPath("$.code").value("NOT_IMPLEMENTED"));
    }
}
