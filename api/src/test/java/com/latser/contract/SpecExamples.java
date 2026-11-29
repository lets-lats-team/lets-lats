package com.latser.contract;

import org.springframework.test.web.servlet.MockMvc;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;
import tools.jackson.databind.node.ArrayNode;
import tools.jackson.databind.node.ObjectNode;

import java.nio.charset.StandardCharsets;

import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;

/** 계약의 예시 값으로 요청 본문을 만든다. 예시가 실제로 올바른 요청인지도 함께 확인된다. */
final class SpecExamples {

    static final JsonMapper JSON = JsonMapper.builder().build();

    private final JsonNode schemas;

    private SpecExamples(JsonNode doc) {
        this.schemas = doc.path("components").path("schemas");
    }

    static SpecExamples load(MockMvc mvc) throws Exception {
        String body = mvc.perform(get("/v3/api-docs")).andReturn().getResponse().getContentAsString(StandardCharsets.UTF_8);
        return new SpecExamples(JSON.readTree(body));
    }

    /** 스키마 이름으로 예시 객체를 만든다. 고쳐 쓸 수 있게 새 객체를 돌려준다. */
    ObjectNode body(String schema) {
        return (ObjectNode) example(schemas.path(schema));
    }

    private JsonNode example(JsonNode schema) {
        if (schema.has("$ref")) {
            String ref = schema.path("$ref").asString();
            return example(schemas.path(ref.substring(ref.lastIndexOf('/') + 1)));
        }
        if (schema.has("allOf")) {
            return example(schema.path("allOf").get(0));
        }
        if (schema.has("oneOf")) {
            return example(schema.path("oneOf").get(0));
        }
        if (schema.has("example")) {
            return schema.path("example").deepCopy();
        }
        if (schema.has("properties")) {
            ObjectNode node = JSON.createObjectNode();
            schema.path("properties").properties().forEach(p -> node.set(p.getKey(), example(p.getValue())));
            return node;
        }
        if (schema.path("additionalProperties").isObject()) {
            ObjectNode node = JSON.createObjectNode();
            node.set("sample", example(schema.path("additionalProperties")));
            return node;
        }
        if (schema.has("items")) {
            ArrayNode array = JSON.createArrayNode();
            array.add(example(schema.path("items")));
            return array;
        }
        throw new IllegalStateException("예시를 만들 수 없는 스키마: " + schema);
    }
}
