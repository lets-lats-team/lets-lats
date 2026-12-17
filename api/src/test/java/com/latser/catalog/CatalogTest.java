package com.latser.catalog;

import com.latser.TestcontainersConfiguration;
import com.latser.analysis.ElementKind;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.context.annotation.Import;
import org.springframework.test.web.servlet.MockMvc;
import tools.jackson.databind.json.JsonMapper;

import java.io.ByteArrayInputStream;
import java.nio.charset.StandardCharsets;

import static org.hamcrest.Matchers.contains;
import static org.hamcrest.Matchers.hasSize;
import static org.hamcrest.Matchers.nullValue;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/** LG 모델 목록(A17) */
@SpringBootTest
@AutoConfigureMockMvc
@Import(TestcontainersConfiguration.class)
class CatalogTest {

    @Autowired
    MockMvc mvc;

    @Autowired
    JsonMapper mapper;

    @Autowired
    Catalog catalog;

    @Test
    void blocksUnverifiedModelsButKeepsVerifiedOnes() throws Exception {
        // suggest는 워커만 쓰는 값이라 API 모델에는 없다. 파일에 있어도 읽기를 막지 않아야 한다
        String json = """
                {"latsVersion": "1.9.14.0", "models": [
                  {"model": "ODU-OK", "kind": "OUTDOOR_UNIT", "name": "a", "coolingKw": 10.0, "series": "S", "shdVerified": true, "suggest": true},
                  {"model": "ODU-NO", "kind": "OUTDOOR_UNIT", "name": "b", "coolingKw": 10.0, "series": "S", "shdVerified": false, "suggest": false},
                  {"model": "IDU-OK", "kind": "INDOOR_UNIT", "name": "c", "coolingKw": 3.0, "shdVerified": true, "suggest": true},
                  {"model": "IDU-NO", "kind": "INDOOR_UNIT", "name": "d", "coolingKw": 3.0, "shdVerified": false, "suggest": false}]}""";
        Catalog catalog = new Catalog(JsonMapper.builder().build(),
                new ByteArrayInputStream(json.getBytes(StandardCharsets.UTF_8)));
        assertTrue(catalog.has("ODU-OK", ElementKind.OUTDOOR_UNIT));
        assertFalse(catalog.has("ODU-NO", ElementKind.OUTDOOR_UNIT));
        assertTrue(catalog.has("IDU-OK", ElementKind.INDOOR_UNIT));
        assertFalse(catalog.has("IDU-NO", ElementKind.INDOOR_UNIT));
        assertFalse(catalog.has("ODU-OK", ElementKind.INDOOR_UNIT));
    }

    /** 필수 값이 없거나 null인 항목은 0이나 거짓으로 채우지 않고 서버 시작을 막는다. 앱에서 쓰는 JsonMapper로 확인한다 */
    @ParameterizedTest
    @ValueSource(strings = {
            "{\"model\": \"X\", \"kind\": \"INDOOR_UNIT\", \"name\": \"a\", \"coolingKw\": 3.0}",
            "{\"model\": \"X\", \"kind\": \"INDOOR_UNIT\", \"name\": \"a\", \"coolingKw\": 3.0, \"shdVerified\": null}",
            "{\"model\": \"X\", \"kind\": \"OUTDOOR_UNIT\", \"name\": \"a\", \"coolingKw\": 3.0, \"series\": \"S\"}",
            "{\"model\": \"X\", \"kind\": \"INDOOR_UNIT\", \"name\": \"a\", \"shdVerified\": true}",
            "{\"model\": \"X\", \"kind\": \"INDOOR_UNIT\", \"name\": \"a\", \"coolingKw\": null, \"shdVerified\": true}"})
    void failsToStartWhenRequiredValueIsMissingOrNull(String model) {
        String json = "{\"latsVersion\": \"1.9.14.0\", \"models\": [" + model + "]}";
        assertThrows(Exception.class, () -> new Catalog(mapper, new ByteArrayInputStream(json.getBytes(StandardCharsets.UTF_8))));
    }

    /** 저장소 catalog 파일(앱 기본 생성자)에서 LATS에서 확인하지 않은 국내 모델은 막히고 기존 모델은 허용된다 */
    @Test
    void realCatalogBlocksNewModelsAndKeepsExistingOnes() {
        assertFalse(catalog.has("RNW0401A2S", ElementKind.INDOOR_UNIT));
        assertFalse(catalog.has("RPUW181X9H", ElementKind.OUTDOOR_UNIT));
        assertTrue(catalog.has("RNW020PC2S", ElementKind.INDOOR_UNIT));
        assertTrue(catalog.has("RP-W222X9T", ElementKind.OUTDOOR_UNIT));
        // 모든 항목이 지금 표시한 값 그대로 허용되거나 막힌다
        assertTrue(catalog.models().stream().allMatch(m -> catalog.has(m.model(), m.kind()) == m.shdVerified()));
    }

    @Test
    void listsModels()throws Exception {
        mvc.perform(get("/api/catalog/models")).andExpect(status().isOk())
                .andExpect(jsonPath("$", hasSize(955)))
                .andExpect(jsonPath("$[?(@.model == 'RPUW082X9V')].kind", contains("OUTDOOR_UNIT")))
                .andExpect(jsonPath("$[?(@.model == 'RNW072PA2S')].name", contains("인공지능 3.0 듀얼베인 카세트 - 일반")))
                .andExpect(jsonPath("$[?(@.model == 'RNW072PA2S')].coolingKw", contains(7.2)))
                .andExpect(jsonPath("$[?(@.model == 'RP-W26FX9V')].series", contains("SUPER 5")))
                .andExpect(jsonPath("$[?(@.model == 'RNW072PA2S')].series", contains(nullValue())))
                .andExpect(jsonPath("$[?(@.model == 'RNW072PA2S')].shdVerified", contains(true)))
                .andExpect(jsonPath("$[?(@.model == 'RPUW081X9H')].shdVerified", contains(false)))
                .andExpect(jsonPath("$[?(@.model == 'RPUW081X9H')].series", contains("SUPER 5")))
                .andExpect(jsonPath("$[?(@.model == 'RNW1101A2S')].shdDraft", contains(true)))
                .andExpect(jsonPath("$[?(@.model == 'RNW0401A2S')].shdVerified", contains(false)))
                .andExpect(jsonPath("$[?(@.model == 'RPUW181X9H')].shdVerified", contains(false)))
                .andExpect(jsonPath("$[?(@.model == 'RNW020PC2S')].shdVerified", contains(true)))
                .andExpect(jsonPath("$[?(@.model == 'RP-W222X9T')].shdVerified", contains(true)))
                .andExpect(jsonPath("$[0].suggest").doesNotExist());
    }
}
