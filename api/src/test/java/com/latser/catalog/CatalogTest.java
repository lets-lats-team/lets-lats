package com.latser.catalog;

import com.latser.TestcontainersConfiguration;
import com.latser.analysis.ElementKind;
import org.junit.jupiter.api.Test;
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

    @Test
    void blocksUnverifiedOutdoorButKeepsVerifiedOutdoorAndIndoor() throws Exception {
        String json = """
                {"latsVersion": "1.9.14.0", "models": [
                  {"model": "ODU-OK", "kind": "OUTDOOR_UNIT", "name": "a", "coolingKw": 10.0, "series": "S", "shdVerified": true},
                  {"model": "ODU-NO", "kind": "OUTDOOR_UNIT", "name": "b", "coolingKw": 10.0, "series": "S", "shdVerified": false},
                  {"model": "IDU-1", "kind": "INDOOR_UNIT", "name": "c", "coolingKw": 3.0}]}""";
        Catalog catalog = new Catalog(JsonMapper.builder().build(),
                new ByteArrayInputStream(json.getBytes(StandardCharsets.UTF_8)));
        assertTrue(catalog.has("ODU-OK", ElementKind.OUTDOOR_UNIT));
        assertFalse(catalog.has("ODU-NO", ElementKind.OUTDOOR_UNIT));
        assertTrue(catalog.has("IDU-1", ElementKind.INDOOR_UNIT));
    }

    @Test
    void listsModels()throws Exception {
        mvc.perform(get("/api/catalog/models")).andExpect(status().isOk())
                .andExpect(jsonPath("$", hasSize(307)))
                .andExpect(jsonPath("$[?(@.model == 'RPUW082X9V')].kind", contains("OUTDOOR_UNIT")))
                .andExpect(jsonPath("$[?(@.model == 'RNW072PA2S')].name", contains("인공지능 3.0 듀얼베인 카세트 - 일반")))
                .andExpect(jsonPath("$[?(@.model == 'RNW072PA2S')].coolingKw", contains(7.2)))
                .andExpect(jsonPath("$[?(@.model == 'RP-W26FX9V')].series", contains("SUPER 5")))
                .andExpect(jsonPath("$[?(@.model == 'RNW072PA2S')].series", contains(nullValue())));
    }
}
