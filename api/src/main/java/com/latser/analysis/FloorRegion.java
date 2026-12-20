package com.latser.analysis;

import com.latser.common.Nullable;
import io.swagger.v3.oas.annotations.media.Schema;
import tools.jackson.databind.JsonNode;

import java.util.ArrayList;
import java.util.List;

@Schema(description = "원본에서 확인한 층 평면 영역. 외곽 좌표는 mm다")
public record FloorRegion(
        @Schema(example = "floor-1") String id,
        @Schema(example = "1층") String floor,
        @Schema(example = "1층 (설치)") String label,
        @Schema(example = "1") @Nullable Integer level,
        @Schema(example = "INSTALLATION") String purpose,
        @Schema(example = "[[0.0, 0.0], [5000.0, 0.0], [5000.0, 4000.0], [0.0, 0.0]]") List<List<Double>> outline,
        @Schema(example = "12") @Nullable Integer indoorCount,
        @Schema(example = "1") @Nullable Integer outdoorCount) {

    static List<FloorRegion> read(JsonNode graph, double scale) {
        List<FloorRegion> result = new ArrayList<>();
        for (JsonNode row : graph.path("floorRegions")) {
            List<List<Double>> outline = new ArrayList<>();
            for (JsonNode p : row.path("outline")) {
                List<Double> point = point(p, scale);
                if (!point.isEmpty()) outline.add(point);
            }
            if (outline.size() < 3 || outline.size() != row.path("outline").size()
                    || row.path("id").asString("").isBlank() || row.path("floor").asString("").isBlank()) continue;
            result.add(new FloorRegion(row.path("id").asString(), row.path("floor").asString(),
                    row.path("label").asString(row.path("floor").asString()), integer(row, "level"),
                    row.path("purpose").asString(), outline, integer(row, "indoorCount"), integer(row, "outdoorCount")));
        }
        return result;
    }

    static List<Double> point(JsonNode p, double scale) {
        if (!p.isArray() || p.size() != 2 || !p.path(0).isNumber() || !p.path(1).isNumber()) return List.of();
        double x = TopologyBuilder.mm(p.path(0).asDouble(), scale);
        double y = TopologyBuilder.mm(p.path(1).asDouble(), scale);
        return Double.isFinite(x) && Double.isFinite(y) ? List.of(x, y) : List.of();
    }

    static @Nullable Integer integer(JsonNode row, String field) {
        return row.path(field).isIntegralNumber() ? row.path(field).asInt() : null;
    }
}
