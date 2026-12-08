package com.latser.catalog;

import com.latser.analysis.ElementKind;
import org.springframework.core.io.ClassPathResource;
import org.springframework.stereotype.Component;
import tools.jackson.core.type.TypeReference;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;

import java.io.IOException;
import java.io.InputStream;
import java.util.List;

/** SHD에 쓸 수 있는 LG 모델 목록 */
@Component
public class Catalog {

    private final String latsVersion;
    private final List<CatalogModel> models;

    /** 워커와 같은 저장소 루트의 catalog 파일이다. 빌드가 리소스로 넣고 파일이 없으면 서버가 뜨지 않는다 */
    Catalog(JsonMapper json) throws IOException {
        try (InputStream file = new ClassPathResource("catalog/lats-1.9.14.0-models.json").getInputStream()) {
            JsonNode catalog = json.readTree(file);
            latsVersion = catalog.get("latsVersion").asString();
            models = json.readerFor(new TypeReference<List<CatalogModel>>() {
            }).readValue(catalog.path("models"));
        }
    }

    /** SHD를 만들 수 있는 LATS 버전 */
    public String latsVersion() {
        return latsVersion;
    }

    List<CatalogModel> models() {
        return models;
    }

    /** SHD에 적힌 이름을 LATS가 그대로 찾으므로 글자까지 같아야 한다. 제품 계열은 하나뿐이라 따로 보지 않는다 */
    public boolean has(String model, ElementKind kind) {
        return models.stream().anyMatch(m -> m.model().equals(model) && m.kind() == kind);
    }
}
