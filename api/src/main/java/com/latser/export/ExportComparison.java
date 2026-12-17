package com.latser.export;

import com.latser.common.Examples;
import com.latser.common.NotFoundException;
import com.latser.common.Nullable;
import io.swagger.v3.oas.annotations.media.Schema;
import tools.jackson.databind.JsonNode;

import java.util.ArrayList;
import java.util.List;
import java.util.UUID;

@Schema(description = "출력 시점에 고정한 비교 기준. 이전 출력에 없는 도면값은 null이다")
public record ExportComparison(
        @Schema(example = Examples.EXPORT_ID) UUID exportId,
        @Schema(example = "1.9.14.0") String targetVersion,
        @Schema(example = "ODU-1") String systemName,
        @Schema(example = "RPUW122X9V") String outdoorModel,
        List<ComparisonSegment> segments) {

    public record ComparisonSegment(
            @Schema(description = "실외기 아래 첫 구간은 0이고 다음 분지마다 자식 순번을 붙인다", example = "01") String path,
            @Schema(example = "seg-3") String segmentKey,
            @Schema(example = "4.0") double lengthM,
            @Schema(example = "1") int elbows,
            @Schema(example = "2") @Nullable String tag,
            @Schema(example = "RNW040PC2S") @Nullable String indoorModel,
            @Schema(example = "PBL-3501H2") @Nullable String branchModel,
            @Schema(example = "ATTRIBUTE") @Nullable String branchSource,
            @Schema(example = "6.35") @Nullable Double drawingLiquidMm,
            @Schema(example = "LEGEND") @Nullable String liquidSource,
            @Schema(example = "12.7") @Nullable Double drawingGasMm,
            @Schema(example = "LABEL") @Nullable String gasSource,
            @Schema(example = "9.52") @Nullable Double confirmedLiquidMm,
            @Schema(example = "15.88") @Nullable Double confirmedGasMm) {
    }

    static ExportComparison of(UUID id, String version, JsonNode snapshot) {
        List<ComparisonSegment> rows = new ArrayList<>();
        collect(snapshot.path("root"), "0", 1, rows);
        return new ExportComparison(id, version, text(snapshot, "system_name"),
                text(snapshot.path("outdoor"), "model"), rows);
    }

    // SHD 작성기가 실내기 태그를 부여하는 순서로 순회한다. 분지관 모델과 ID는 검사 중 바뀔 수 있다.
    private static int collect(JsonNode node, String path, int tag, List<ComparisonSegment> rows) {
        String type = text(node, "type");
        boolean indoor = type.equals("INDOOR");
        JsonNode children = node.path("children");
        JsonNode pipe = node.path("pipe");
        if ((!indoor && !type.equals("BRANCH")) || children.size() != (indoor ? 0 : 2)
                || !pipe.path("real_m").isNumber() || !pipe.path("elbows").isIntegralNumber()) {
            throw new NotFoundException();
        }
        JsonNode d = node.path("drawing");
        rows.add(new ComparisonSegment(path, text(node, "segmentKey"), pipe.get("real_m").asDouble(),
                pipe.get("elbows").asInt(), indoor ? String.valueOf(tag) : null, indoor ? text(node, "model") : null,
                d.path("branchModel").asString(null), d.path("branchSource").asString(null),
                number(d, "liquidMm"), d.path("liquidSource").asString(null),
                number(d, "gasMm"), d.path("gasSource").asString(null),
                number(pipe, "liquid_mm"), number(pipe, "gas_mm")));
        if (indoor) {
            return tag + 1;
        }
        int next = collect(children.path(0), path + "0", tag, rows);
        return collect(children.path(1), path + "1", next, rows);
    }

    private static String text(JsonNode node, String key) {
        String value = node.path(key).asString("");
        if (value.isBlank()) {
            throw new NotFoundException();
        }
        return value;
    }

    private static Double number(JsonNode node, String key) {
        return node.path(key).isNumber() ? node.get(key).asDouble() : null;
    }
}
