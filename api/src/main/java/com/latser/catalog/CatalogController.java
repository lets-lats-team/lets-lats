package com.latser.catalog;

import com.latser.common.ErrorResponses;
import io.swagger.v3.oas.annotations.Operation;
import org.springframework.core.io.ClassPathResource;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;
import tools.jackson.core.type.TypeReference;
import tools.jackson.databind.json.JsonMapper;

import java.io.IOException;
import java.io.InputStream;
import java.util.List;

import static com.latser.common.ErrorCode.UNAUTHENTICATED;

@RestController
class CatalogController {

    private final List<CatalogModel> models;

    /** 워커와 같은 저장소 루트의 catalog 파일이다. 빌드가 리소스로 넣고 파일이 없으면 서버가 뜨지 않는다 */
    CatalogController(JsonMapper json) throws IOException {
        try (InputStream file = new ClassPathResource("catalog/lats-1.9.14.0-models.json").getInputStream()) {
            models = json.readerFor(new TypeReference<List<CatalogModel>>() {
            }).readValue(json.readTree(file).path("models"));
        }
    }

    @Operation(summary = "A17 LG 모델 목록", description = "장비 검토 항목에서 모델을 고를 때 쓴다. 검토 항목의 modelCandidates에 원하는 모델이 없을 때 보여 준다.")
    @GetMapping("/api/catalog/models")
    @ErrorResponses(UNAUTHENTICATED)
    List<CatalogModel> models() {
        return models;
    }
}
