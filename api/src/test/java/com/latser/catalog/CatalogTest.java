package com.latser.catalog;

import com.latser.TestcontainersConfiguration;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.context.annotation.Import;
import org.springframework.test.web.servlet.MockMvc;

import static org.hamcrest.Matchers.contains;
import static org.hamcrest.Matchers.hasSize;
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
    void listsModels() throws Exception {
        mvc.perform(get("/api/catalog/models")).andExpect(status().isOk())
                .andExpect(jsonPath("$", hasSize(106)))
                .andExpect(jsonPath("$[?(@.model == 'RPUW082X9V')].kind", contains("OUTDOOR_UNIT")))
                .andExpect(jsonPath("$[?(@.model == 'RNW072PA2S')].name", contains("인공지능 3.0 듀얼베인 카세트 - 일반")))
                .andExpect(jsonPath("$[?(@.model == 'RNW072PA2S')].coolingKw", contains(7.2)));
    }
}
