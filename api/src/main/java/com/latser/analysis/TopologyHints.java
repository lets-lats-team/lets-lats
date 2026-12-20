package com.latser.analysis;

import com.fasterxml.jackson.annotation.JsonInclude;
import com.latser.common.Nullable;
import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.Valid;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;

import java.util.List;

@Schema(description = "A04 분석에 적용된 배관 잇기와 장비 종류 지정. 좌표는 mm, y축 위쪽(GET /topology와 같다). floors는 층(to) - 층(from)이다")
public record TopologyHints(
        @NotNull @Size(max = 500) List<@NotNull @Valid LinkHint> links,
        @NotNull @Size(max = 500) List<@NotNull @Valid UnitHint> units,
        @Schema(description = "담당자가 해제한 자동 연결의 식별자", example = "[\"AUTO-1234567890abcdef\"]")
        @JsonInclude(JsonInclude.Include.NON_EMPTY)
        @Nullable @Size(max = 500) List<@NotNull @Pattern(regexp = "AUTO-[0-9a-f]{16}") String> excludedAutoLinks) {

    public TopologyHints {
        links = links == null ? List.of() : List.copyOf(links);
        units = units == null ? List.of() : List.copyOf(units);
        excludedAutoLinks = excludedAutoLinks == null ? List.of() : List.copyOf(excludedAutoLinks);
    }

    @Schema(name = "TopologyLinkHint", description = "열린 끝과 열린 끝 또는 실외기를 잇는 지정")
    public record LinkHint(
            @Schema(description = "출발 좌표 [x, y](mm)", example = "[1000.0, 2000.0]")
            @NotNull @Size(min = 2, max = 2) List<@NotNull Double> from,
            @Schema(description = "도착 좌표 [x, y](mm)", example = "[3500.0, 2000.0]")
            @NotNull @Size(min = 2, max = 2) List<@NotNull Double> to,
            @Schema(description = "층 차이. 층(to) - 층(from)", example = "0")
            @NotNull @Min(-100) @Max(100) Integer floors,
            @Schema(description = "도면에서 다시 확인할 연결 후보 묶음. 직접 지정하면 생략한다",
                    example = "GAP-1234567890abcdef")
            @JsonInclude(JsonInclude.Include.NON_NULL)
            @Nullable @Pattern(regexp = "(CONTACT|GAP|RISER|AGENT)-[0-9a-f]{16}") String candidate,
            @Schema(description = "지정할 때 보인 출발 이름", example = "2층 실내기 5대")
            @JsonInclude(JsonInclude.Include.NON_NULL) @Nullable @Size(max = 500) String fromLabel,
            @Schema(description = "지정할 때 보인 도착 이름", example = "옥상 실외기 A")
            @JsonInclude(JsonInclude.Include.NON_NULL) @Nullable @Size(max = 500) String toLabel) {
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
