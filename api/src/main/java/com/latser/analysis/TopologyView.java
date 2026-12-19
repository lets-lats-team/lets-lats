package com.latser.analysis;

import com.latser.common.Examples;
import com.latser.common.Nullable;
import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.Size;

import java.util.List;

@Schema(description = "A04B 배관 잇기 화면용 배관 묶음과 열린 끝, 장비 좌표. 좌표는 mm, 도면 좌표계(y 위쪽)다")
public record TopologyView(
        Preview.Bounds bounds,
        @Schema(description = "자리를 찾지 못한 배관 잇기 지정 수", example = "0") int unmatchedLinkHints,
        @Schema(description = "자리를 찾지 못한 장비 종류 지정 수", example = "0") int unmatchedUnitHints,
        List<Fragment> fragments) {

    @Schema(name = "TopologyFragment", description = "계통 또는 아직 실외기에 이어지지 않은 배관 묶음")
    public record Fragment(
            @Schema(example = Examples.SYSTEM_KEY) String systemKey,
            @Schema(description = "null이면 완성된 계통. NO_OUTDOOR, DISCONNECTED, CYCLE, MULTIPLE_OUTDOOR, NOT_BINARY, UNKNOWN_UNIT_KIND 등",
                    example = "NO_OUTDOOR") @Nullable String holdReason,
            @Schema(description = "이 묶음에 속한 실내기 수", example = "3") int indoorUnitCount,
            List<Pipe> pipes,
            List<Terminal> terminals,
            List<Unit> units,
            @Schema(description = "같은 후보 번호의 접속을 모두 확인한 뒤 함께 적용한다. 좌표 단위는 mm다")
            List<TopologyHints.LinkHint> suggestions,
            List<AutomaticLink> automaticLinks,
            @Schema(description = "담당자가 해제한 자동 연결의 좌표와 근거")
            List<AutomaticLink> excludedAutomaticLinks,
            @Schema(example = "[\"2F-01\"]")
            List<String> systemNames,
            @Schema(example = "[\"이을 끝을 확인해야 합니다.\"]")
            List<String> connectionReasons) {
    }

    @Schema(name = "TopologyAutomaticLink", description = "배관 계통도와 이름표로 확인한 자동 연결과 근거")
    public record AutomaticLink(
            @Schema(example = "AUTO-1234567890abcdef") String id,
            @Schema(example = "[1000.0, 2000.0]") List<Double> from,
            @Schema(example = "[3500.0, 2000.0]") List<Double> to,
            @Schema(example = "-2") int floors,
            @Schema(example = "배관 계통도와 이름표 2F-01의 소속이 같아 자동으로 이었습니다.") String reason,
            @Schema(example = "[\"AF01\", \"AF02\"]") List<String> handles) {
    }

    @Schema(name = "TopologyPipe", description = "배관 폴리라인(mm)")
    public record Pipe(
            @Schema(description = "[x, y] 점 목록(mm)", example = "[[1200.0, 3400.0], [5200.0, 3400.0]]")
            @Size(min = 2) List<@Size(min = 2, max = 2) List<Double>> points) {
    }

    @Schema(name = "TopologyTerminal", description = "배관 끝점(mm). OPEN만 이을 수 있으며 INDOOR, OUTDOOR, UNIT과 PENDING_UNIT(장비 접속 의심)은 제외한다.")
    public record Terminal(
            @Schema(example = "1200.0") double x,
            @Schema(example = "3400.0") double y,
            @Schema(example = "OPEN") String kind) {
    }

    @Schema(name = "TopologyUnit", description = "장비 위치(mm). kind는 INDOOR, OUTDOOR, UNIT")
    public record Unit(
            @Schema(example = "1200.0") double x,
            @Schema(example = "3900.0") double y,
            @Schema(example = "OUTDOOR") String kind) {
    }
}
