package com.latser.common;

import io.swagger.v3.core.converter.ModelConverters;
import io.swagger.v3.oas.models.OpenAPI;
import io.swagger.v3.oas.models.PathItem;
import io.swagger.v3.oas.models.info.Info;
import io.swagger.v3.oas.models.media.Schema;
import io.swagger.v3.oas.models.media.StringSchema;
import io.swagger.v3.oas.models.servers.Server;
import io.swagger.v3.oas.models.examples.Example;
import io.swagger.v3.oas.models.media.Content;
import io.swagger.v3.oas.models.media.MediaType;
import io.swagger.v3.oas.models.responses.ApiResponse;
import org.springdoc.core.customizers.OpenApiCustomizer;
import org.springdoc.core.customizers.OperationCustomizer;
import org.springdoc.core.customizers.PropertyCustomizer;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.PatchMapping;
import org.springframework.web.bind.annotation.PostMapping;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.HashSet;
import java.util.IdentityHashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.stream.Collectors;

/**
 * API 계약 문서 설정.
 * 규칙: 스키마 속성은 nullable로 표시한 것만 null이 될 수 있고, 나머지는 모두 required다.
 */
@Configuration
public class OpenApiConfig {

    static final String PROBLEM_JSON = "application/problem+json";

    /** 부모 스키마(객체 동일성) → @Nullable 필드 이름 */
    private final Map<Schema<?>, Set<String>> nullableByParent = Collections.synchronizedMap(new IdentityHashMap<>());

    @Bean
    OpenAPI latserOpenApi() {
        return new OpenAPI()
                .info(new Info().title("Let's LATS API").version("0.1.0")
                        .description("시연 범위 API 계약. 인증은 세션 쿠키(SESSION)이고 로그인한 뒤의 POST, PATCH는 "
                                + "XSRF-TOKEN 쿠키 값을 X-XSRF-TOKEN 헤더로 보낸다."))
                // 실행 환경마다 바뀌는 서버 주소가 openapi.json에 들어가지 않게 고정한다
                .servers(List.of(new Server().url("/")));
    }

    /**
     * @Nullable 필드를 기록만 한다. 열거형과 판별 유니온은 이 시점에 공유 스키마 객체 자체가 넘어와서
     * 여기서 nullable을 바꾸면 그 스키마를 쓰는 모든 곳이 nullable이 된다. 적용은 contractCustomizer가 한다.
     */
    @Bean
    PropertyCustomizer nullableCustomizer() {
        return (property, type) -> {
            boolean nullable = type.getCtxAnnotations() != null
                    && Arrays.stream(type.getCtxAnnotations()).anyMatch(Nullable.class::isInstance);
            if (nullable && type.getParent() != null && type.getPropertyName() != null) {
                nullableByParent.computeIfAbsent(type.getParent(), k -> new HashSet<>()).add(type.getPropertyName());
            }
            return property;
        };
    }

    /** @ErrorResponses의 code를 상태 코드별 Problem 응답과 code별 예시로 바꾼다. */
    @Bean
    OperationCustomizer errorResponsesCustomizer() {
        return (operation, handlerMethod) -> {
            ErrorResponses errors = handlerMethod.getMethodAnnotation(ErrorResponses.class);
            List<ErrorCode> codes = new ArrayList<>(errors == null ? List.of() : Arrays.asList(errors.value()));
            // 본문을 받는 연산은 모두 Content-Type이 틀리면 415다
            if (operation.getRequestBody() != null) {
                codes.add(ErrorCode.UNSUPPORTED_CONTENT_TYPE);
            }
            // 로그인이 필요한 상태 변경 요청은 X-XSRF-TOKEN 헤더가 없으면 403이다. 가입과 로그인은 로그인 전이라 빠진다
            boolean changesState = handlerMethod.hasMethodAnnotation(PostMapping.class)
                    || handlerMethod.hasMethodAnnotation(PatchMapping.class)
                    || handlerMethod.hasMethodAnnotation(DeleteMapping.class);
            if (changesState && codes.contains(ErrorCode.UNAUTHENTICATED)) {
                codes.add(ErrorCode.CSRF_TOKEN_INVALID);
            }
            Map<Integer, MediaType> byStatus = new LinkedHashMap<>();
            for (ErrorCode code : codes) {
                MediaType media = byStatus.computeIfAbsent(code.status().value(), s -> new MediaType()
                        .schema(new Schema<>().$ref("#/components/schemas/Problem")));
                media.addExamples(code.name(), new Example().summary(code.message()).value(exampleBody(code)));
            }
            byStatus.forEach((status, media) -> operation.getResponses().addApiResponse(String.valueOf(status),
                    new ApiResponse().description(HttpStatus.valueOf(status).getReasonPhrase())
                            .content(new Content().addMediaType(PROBLEM_JSON, media))));
            return operation;
        };
    }

    private static Map<String, Object> exampleBody(ErrorCode code) {
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("type", "about:blank");
        body.put("title", code.status().getReasonPhrase());
        body.put("status", code.status().value());
        body.put("detail", code.message());
        body.put("instance", "");  // contractCustomizer가 연산 경로로 바꾼다
        body.put("code", code.name());
        switch (code) {
            case VALIDATION_FAILED -> body.put("errors", List.of(Map.of("field", "name", "message", "비어 있을 수 없습니다.")));
            case REVIEW_VERSION_CONFLICT -> body.put("currentReviewVersion", 4);
            case ANALYSIS_NOT_READY -> body.put("currentState", "RUNNING");
            case EXPORT_NOT_CHECKABLE -> body.put("currentState", "QUEUED");
            case UNSUPPORTED_MEDIA_TYPE -> body.put("allowedExtensions", List.of("dwg", "dxf"));
            case TARGET_VERSION_MISMATCH -> body.put("expectedVersion", "1.9.14.0");
            case SHD_REQUIRED_UNCONFIRMED -> body.put("items", List.of(Map.of("itemId", Examples.REVIEW_ITEM_ID,
                    "targetKey", "OAC-5-1:seg-12:length", "kind", "CAD_VALUE", "status", "HELD", "holdCode", "USER_HELD")));
            case SHD_MODEL_UNSUPPORTED, SHD_DRAFT_CONFIRMATION_REQUIRED -> body.put("items", List.of(Map.of("itemId", Examples.REVIEW_ITEM_ID,
                    "targetKey", "OAC-5-1:idu-1", "kind", "CAD_VALUE", "status", "CONFIRMED")));
            default -> { }
        }
        return body;
    }

    @Bean
    OpenApiCustomizer contractCustomizer() {
        return openApi -> {
            Map<String, Schema> schemas = openApi.getComponents().getSchemas();
            schemas.putAll(ModelConverters.getInstance().readAll(Problem.class));
            describeErrorCodes(schemas.get("Problem"));
            schemas.values().forEach(this::applyNullable);
            schemas.values().forEach(OpenApiConfig::markRequired);
            schemas.values().forEach(s -> addDiscriminatorToSubtypes(s, schemas));
            // MANUAL 근거는 문서가 없어 documentId가 늘 null이다. 공통 필드로 읽을 수 있게 null 전용으로 둔다
            Schema<?> manual = schemas.get("ManualSourceRef");
            manual.getProperties().put("documentId", nullOnly());
            // 다른 근거처럼 늘 보내는 필드라 required에 둔다. 생성 타입에 undefined가 섞이지 않는다
            manual.addRequiredItem("documentId");
            // HOLD에 value를 넣은 요청을 목 서버와 계약 검증기도 거부하게 한다
            schemas.get("HoldReviewChange").setAdditionalProperties(false);
            schemas.values().forEach(OpenApiConfig::dropUnboundedMaxItems);
            schemas.values().forEach(OpenApiConfig::deriveItemExamples);
            if (openApi.getPaths() != null) {
                openApi.getPaths().forEach(OpenApiConfig::setProblemInstances);
            }
        };
    }

    /** 알려진 code 목록을 ErrorCode에서 만들어 코드와 문서가 어긋나지 않게 한다. 501 껍데기 전용 코드는 뺀다. */
    private static void describeErrorCodes(Schema<?> problem) {
        String known = Arrays.stream(ErrorCode.values()).filter(c -> c != ErrorCode.NOT_IMPLEMENTED)
                .map(Enum::name).collect(Collectors.joining(", "));
        problem.getProperties().get("code").setDescription("오류 코드. 알려진 값: " + known + ". 새 값이 더해질 수 있다.");
    }

    /** 오류 예시의 instance를 그 연산의 경로(예시 ID 대입)로 둔다. */
    private static void setProblemInstances(String path, PathItem item) {
        String instance = path.replace("{projectId}", Examples.PROJECT_ID)
                .replace("{analysisId}", Examples.ANALYSIS_ID)
                .replace("{exportId}", Examples.EXPORT_ID)
                .replace("{documentId}", Examples.DOCUMENT_ID);
        item.readOperations().forEach(op -> op.getResponses().values().forEach(r -> {
            MediaType media = r.getContent() == null ? null : r.getContent().get(PROBLEM_JSON);
            if (media == null || media.getExamples() == null) {
                return;
            }
            media.getExamples().values().forEach(ex -> {
                if (ex.getValue() instanceof Map<?, ?> body) {
                    @SuppressWarnings("unchecked") Map<String, Object> m = (Map<String, Object>) body;
                    m.put("instance", instance);
                }
            });
        }));
    }

    /**
     * 목록과 맵의 예시를 원소와 값에도 내려 준다. springdoc은 필드 예시를 원소 스키마에 그대로 복사해
     * 점 하나 자리에 점 목록이 들어간다. 그래서 원소 예시는 부모 예시의 첫 원소로 덮어쓴다.
     */
    private static void deriveItemExamples(Schema<?> schema) {
        if (schema.getProperties() != null) {
            schema.getProperties().values().forEach(OpenApiConfig::deriveItemExamples);
        }
        Object first = firstElement(schema.getExample());
        if (schema.getItems() != null) {
            if (first != null && schema.getItems().get$ref() == null) {
                schema.getItems().setExample(first);
            }
            deriveItemExamples(schema.getItems());
        }
        if (schema.getAdditionalProperties() instanceof Schema<?> values) {
            if (first != null && values.get$ref() == null) {
                values.setExample(first);
            }
            deriveItemExamples(values);
        }
    }

    /** @Size(min=....)만 쓰면 maxItems에 Integer.MAX_VALUE가 들어간다. 상한이 없다는 뜻이므로 지운다. */
    private static void dropUnboundedMaxItems(Schema<?> schema) {
        if (schema.getMaxItems() != null && schema.getMaxItems() == Integer.MAX_VALUE) {
            schema.setMaxItems(null);
        }
        if (schema.getProperties() != null) {
            schema.getProperties().values().forEach(OpenApiConfig::dropUnboundedMaxItems);
        }
        if (schema.getItems() != null) {
            dropUnboundedMaxItems(schema.getItems());
        }
    }

    /** 배열의 첫 원소나 객체의 첫 값을 돌려준다. swagger-core는 JSON 예시를 JsonNode로 들고 있다. */
    private static Object firstElement(Object example) {
        // JsonNode와 List는 모두 Iterable이다. JsonNode 객체는 값을 차례로 내놓는다
        if (example instanceof Iterable<?> items) {
            var it = items.iterator();
            return it.hasNext() ? it.next() : null;
        }
        if (example instanceof Map<?, ?> map && !map.isEmpty()) {
            return map.values().iterator().next();
        }
        return null;
    }

    /**
     * 공유 스키마에 번진 nullable을 지우고 @Nullable 필드에만 붙인다. 3.0에서는 $ref 옆의 nullable이 무시된다.
     * allOf로 감싸면 생성 타입이 판별 필드를 잃는다(Omit). 그래서 참조와 null 전용 스키마의 oneOf로 둔다.
     */
    private void applyNullable(Schema<?> schema) {
        schema.setNullable(null);
        Set<String> names = nullableByParent.get(schema);
        if (names == null || schema.getProperties() == null) {
            return;
        }
        for (String name : names) {
            Schema<?> p = schema.getProperties().get(name);
            if (p == null) {
                continue;
            }
            if (p.get$ref() != null) {
                // 바깥에 nullable을 두지 않는다. type 없는 nullable은 3.0 검증기가 스키마 오류로 본다
                Schema<?> wrapped = new Schema<>();
                wrapped.oneOf(List.of(new Schema<>().$ref(p.get$ref()), nullOnly()));
                schema.getProperties().put(name, wrapped);
            } else {
                p.setNullable(true);
            }
        }
    }

    /** 값 스키마의 nullable이나 참조를 감싼 oneOf의 null 전용 분기로 null을 받는지 본다. */
    private static boolean acceptsNull(Schema<?> p) {
        return Boolean.TRUE.equals(p.getNullable())
                || (p.getOneOf() != null && p.getOneOf().stream().anyMatch(OpenApiConfig::isNullOnly));
    }

    private static boolean isNullOnly(Schema<?> s) {
        return s.getEnum() != null && s.getEnum().size() == 1 && s.getEnum().get(0) == null;
    }

    /** OpenAPI 3.0에서 null만 허용하는 스키마. nullable은 같은 자리의 type이 있어야 효력이 있다. */
    private static Schema<?> nullOnly() {
        Schema<Object> schema = new Schema<>();
        schema.setType("string");
        schema.setNullable(true);
        schema.setEnum(new ArrayList<>(Collections.singletonList(null)));
        return schema;
    }

    /** null을 받는 필드(applyNullable이 표시한 것)만 빼고 모두 required다. */
    private static void markRequired(Schema<?> schema) {
        if (schema.getProperties() == null) {
            return;
        }
        List<String> required = new ArrayList<>();
        schema.getProperties().forEach((name, p) -> {
            // 목록이나 맵이 null일 수 있다는 표시가 원소에까지 번지지 않게 한다
            if (p.getItems() != null) {
                p.getItems().setNullable(null);
            }
            if (p.getAdditionalProperties() instanceof Schema<?> values) {
                values.setNullable(null);
            }
            if (!acceptsNull(p)) {
                required.add(name);
            }
        });
        schema.setRequired(required.isEmpty() ? null : required);
    }

    /** 판별 유니온의 하위 스키마마다 판별 속성(값 하나짜리 열거형)을 넣어 생성 타입이 좁혀지게 한다. */
    private static void addDiscriminatorToSubtypes(Schema<?> parent, Map<String, Schema> schemas) {
        if (parent.getDiscriminator() == null || parent.getDiscriminator().getMapping() == null) {
            return;
        }
        String property = parent.getDiscriminator().getPropertyName();
        parent.getDiscriminator().getMapping().forEach((value, ref) -> {
            Schema<?> sub = schemas.get(ref.substring(ref.lastIndexOf('/') + 1));
            StringSchema tag = new StringSchema();
            tag.setEnum(List.of(value));
            tag.setExample(value);
            sub.addProperty(property, tag);
            List<String> required = new ArrayList<>(sub.getRequired() == null ? List.of() : sub.getRequired());
            if (!required.contains(property)) {
                required.add(0, property);
            }
            sub.setRequired(required);
        });
        parent.setProperties(null);
        parent.setRequired(null);
    }
}
