package com.latser.analysis;

import com.fasterxml.jackson.annotation.JsonIgnore;
import com.latser.analysis.TopologyHints.LinkHint;
import com.latser.analysis.TopologyHints.UnitHint;
import com.latser.common.InvalidRequestException;
import com.latser.common.Nullable;
import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.Valid;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;

import java.util.List;

@Schema(description = "A03 배관 잇기와 장비 종류 지정 입력. 좌표는 mm, y축 위쪽(GET /topology와 같다). floors는 층(to) - 층(from)이다")
public record TopologyHintsInput(
        @Nullable @Size(max = 500) List<@jakarta.validation.constraints.NotNull @Valid LinkHint> links,
        @Nullable @Size(max = 500) List<@jakarta.validation.constraints.NotNull @Valid UnitHint> units,
        @Schema(description = "담당자가 해제한 자동 연결의 식별자", example = "[\"AUTO-1234567890abcdef\"]")
        @Nullable @Size(max = 500) List<@NotNull @Pattern(regexp = "AUTO-[0-9a-f]{16}") String> excludedAutoLinks) {

    /** Jackson 직렬화 대상이 되지 않도록 is 또는 get 접두사를 쓰지 않고 @JsonIgnore도 함께 둔다 */
    @JsonIgnore
    public boolean hasAny() {
        return (links != null && !links.isEmpty()) || (units != null && !units.isEmpty())
                || (excludedAutoLinks != null && !excludedAutoLinks.isEmpty());
    }

    /** A04 저장과 응답용 정규화. 비어 있으면 null */
    @JsonIgnore
    public TopologyHints normalizedOrNull() {
        if (!hasAny()) {
            return null;
        }
        return new TopologyHints(
                links == null ? List.of() : List.copyOf(links),
                units == null ? List.of() : List.copyOf(units),
                excludedAutoLinks);
    }

    /** JSON 숫자가 double 범위 밖으로 넘쳐 Infinity가 되거나 NaN이 들어온 경우를 400으로 거절한다 */
    void requireFiniteCoordinates() {
        if (links != null) {
            for (int i = 0; i < links.size(); i++) {
                LinkHint link = links.get(i);
                requireFinitePoint("topologyHints.links[%d].from".formatted(i), link.from());
                requireFinitePoint("topologyHints.links[%d].to".formatted(i), link.to());
                if (link.candidate() != null && !link.candidate().startsWith("RISER-") && !link.candidate().startsWith("AGENT-") && link.floors() != 0) {
                    throw new InvalidRequestException("topologyHints.links[%d].floors".formatted(i),
                            "연결 후보는 같은 층에서만 적용할 수 있습니다.");
                }
            }
        }
        if (units != null) {
            for (int i = 0; i < units.size(); i++) {
                UnitHint unit = units.get(i);
                if (!Double.isFinite(unit.x())) {
                    throw new InvalidRequestException("topologyHints.units[%d].x".formatted(i), "유한한 숫자여야 합니다.");
                }
                if (!Double.isFinite(unit.y())) {
                    throw new InvalidRequestException("topologyHints.units[%d].y".formatted(i), "유한한 숫자여야 합니다.");
                }
            }
        }
    }

    private static void requireFinitePoint(String field, List<Double> point) {
        for (int axis = 0; axis < point.size(); axis++) {
            if (!Double.isFinite(point.get(axis))) {
                throw new InvalidRequestException("%s[%d]".formatted(field, axis), "유한한 숫자여야 합니다.");
            }
        }
    }
}
