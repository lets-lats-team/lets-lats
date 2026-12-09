package com.latser.analysis;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.Valid;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;

import java.util.List;

@Schema(description = "A04 분석에 적용된 배관 잇기와 장비 종류 지정. 좌표는 mm, y축 위쪽(GET /topology와 같다). floors는 층(to) - 층(from)이다")
public record TopologyHints(
        @NotNull @Size(max = 500) List<@NotNull @Valid LinkHint> links,
        @NotNull @Size(max = 500) List<@NotNull @Valid UnitHint> units) {

    public TopologyHints {
        links = links == null ? List.of() : List.copyOf(links);
        units = units == null ? List.of() : List.copyOf(units);
    }

    @Schema(name = "TopologyLinkHint", description = "열린 끝과 열린 끝 또는 실외기를 잇는 지정")
    public record LinkHint(
            @Schema(description = "출발 좌표 [x, y](mm)", example = "[1000.0, 2000.0]")
            @NotNull @Size(min = 2, max = 2) List<@NotNull Double> from,
            @Schema(description = "도착 좌표 [x, y](mm)", example = "[3500.0, 2000.0]")
            @NotNull @Size(min = 2, max = 2) List<@NotNull Double> to,
            @Schema(description = "층 차이. 층(to) - 층(from)", example = "2")
            @NotNull @Min(-100) @Max(100) Integer floors) {
    }

    @Schema(name = "TopologyUnitHint", description = "장비 종류 지정")
    public record UnitHint(
            @Schema(description = "x 좌표(mm)", example = "1000.0") @NotNull Double x,
            @Schema(description = "y 좌표(mm)", example = "2000.0") @NotNull Double y,
            @NotNull UnitHintKind kind) {
    }

    @Schema(description = "지정할 장비 종류", enumAsRef = true, example = "OUTDOOR")
    public enum UnitHintKind {
        OUTDOOR, INDOOR
    }
}
