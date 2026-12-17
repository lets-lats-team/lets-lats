package com.latser.catalog;

import com.latser.analysis.ElementKind;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.core.io.ClassPathResource;
import org.springframework.stereotype.Component;
import tools.jackson.core.type.TypeReference;
import tools.jackson.databind.DeserializationFeature;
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
    @Autowired
    Catalog(JsonMapper json) throws IOException {
        this(json, new ClassPathResource("catalog/lats-1.9.14.0-models.json").getInputStream());
    }

    /** 시험에서 작은 목록을 넣으려고 입력을 받는다. 읽은 뒤 닫는다 */
    Catalog(JsonMapper json, InputStream source) throws IOException {
        try (InputStream file = source) {
            var catalog = json.readTree(file);
            latsVersion = catalog.get("latsVersion").asString();
            // coolingKw와 shdVerified가 없거나 null이면 0이나 거짓으로 채우지 않고 읽기를 실패시켜 서버가 뜨지 않게 한다
            models = json.readerFor(new TypeReference<List<CatalogModel>>() {
            }).with(DeserializationFeature.FAIL_ON_NULL_FOR_PRIMITIVES).readValue(catalog.path("models"));
        }
    }

    /** SHD를 만들 수 있는 LATS 버전 */
    public String latsVersion() {
        return latsVersion;
    }

    List<CatalogModel> models() {
        return models;
    }

    public boolean draft(String model, ElementKind kind) {
        return models.stream().anyMatch(m -> m.model().equals(model) && m.kind() == kind
                && !m.shdVerified() && Boolean.TRUE.equals(m.shdDraft()));
    }

    /** SHD에 적힌 이름을 LATS가 그대로 찾으므로 글자까지 같아야 한다. LATS에서 SHD를 열어 확인한 모델(shdVerified)만 허용한다 */
    public boolean has(String model, ElementKind kind) {
        return models.stream().anyMatch(m -> m.model().equals(model) && m.kind() == kind && m.shdVerified());
    }
}
