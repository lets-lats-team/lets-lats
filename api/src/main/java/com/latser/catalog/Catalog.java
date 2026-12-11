package com.latser.catalog;

import com.latser.analysis.ElementKind;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.core.io.ClassPathResource;
import org.springframework.stereotype.Component;
import tools.jackson.core.type.TypeReference;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;

import java.io.IOException;
import java.io.InputStream;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

/** SHD에 쓸 수 있는 LG 모델 목록 */
@Component
public class Catalog {

    private final String latsVersion;
    private final List<CatalogModel> models;
    private final Set<String> unverifiedOutdoors = new HashSet<>();

    /** 워커와 같은 저장소 루트의 catalog 파일이다. 빌드가 리소스로 넣고 파일이 없으면 서버가 뜨지 않는다 */
    @Autowired
    Catalog(JsonMapper json) throws IOException {
        this(json, new ClassPathResource("catalog/lats-1.9.14.0-models.json").getInputStream());
    }

    /** 시험에서 작은 목록을 넣으려고 입력을 받는다. 읽은 뒤 닫는다 */
    Catalog(JsonMapper json, InputStream source) throws IOException {
        try (InputStream file = source) {
            JsonNode catalog = json.readTree(file);
            latsVersion = catalog.get("latsVersion").asString();
            models = json.readerFor(new TypeReference<List<CatalogModel>>() {
            }).readValue(catalog.path("models"));
            // LATS에서 열어 System Check까지 마친 실외기 종류(종류 코드)만 SHD로 만든다. 값이 없으면 확인하지 않은 것으로 본다
            for (JsonNode m : catalog.path("models")) {
                if (m.path("kind").asString().equals("OUTDOOR_UNIT") && !m.path("shdVerified").asBoolean(false)) {
                    unverifiedOutdoors.add(m.path("model").asString());
                }
            }
        }
    }

    /** SHD를 만들 수 있는 LATS 버전 */
    public String latsVersion() {
        return latsVersion;
    }

    List<CatalogModel> models() {
        return models;
    }

    /** SHD에 적힌 이름을 LATS가 그대로 찾으므로 글자까지 같아야 한다. 실외기는 LATS에서 확인한 종류(종류 코드)만 허용한다 */
    public boolean has(String model, ElementKind kind) {
        return models.stream().anyMatch(m -> m.model().equals(model) && m.kind() == kind)
                && !(kind == ElementKind.OUTDOOR_UNIT && unverifiedOutdoors.contains(model));
    }
}
