package com.latser.analysis;

import com.latser.common.Nullable;
import com.latser.common.Examples;
import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.Size;

import java.util.List;

@Schema(description = "2D 미리보기의 배관과 장비 겹. 좌표는 mm, 도면 좌표계(y 위쪽)다. 화면은 y를 뒤집어 SVG로 그린다")
public record Preview(
        @Schema(example = Examples.SYSTEM_KEY) String systemKey,
        Bounds bounds,
        List<PreviewElement> elements,
        List<FloorRegion> floorRegions,
        @Schema(description = "false면 A04A를 부르지 않는다", example = "true") boolean hasBackground) {

    @Schema(description = "좌표 범위(mm)")
    public record Bounds(
            @Schema(example = "0.0") double minX,
            @Schema(example = "0.0") double minY,
            @Schema(example = "61400.0") double maxX,
            @Schema(example = "42000.0") double maxY) {
    }

    @Schema(description = "미리보기 요소. PIPE_SEGMENT는 2점 이상 폴리라인, 나머지는 중심 1점. 검토 항목의 elementId와 연결한다")
    public record PreviewElement(
            @Schema(example = "seg-12") String elementId,
            ElementKind elementKind,
            @Schema(description = "[x, y] 점 목록(mm)", example = "[[1200.0, 3400.0], [5200.0, 3400.0]]")
            @Size(min = 1) List<@Size(min = 2, max = 2) List<Double>> points,
            @Schema(example = "OAC-5-1") @Nullable String tag,
            @Schema(description = "구간 시작 노드", example = "node-3") @Nullable String fromNodeId,
            @Schema(description = "구간 끝 노드", example = "node-4") @Nullable String toNodeId,
            @Schema(description = "판독 엘보 수에 입상 추정치를 더했으면 true", example = "true") @Nullable Boolean riserElbowsEstimated,
            @Schema(description = "구간 계산 안내. installationHeightMissing, installationHeightInput, installationHeightFromDrawing, installationHeightHeld, installationHeightUnverified, installationLengthHeld, recordedLengthUnchanged 등", example = "[\"installationHeightMissing\"]") @Nullable List<String> estimated,
            @Schema(example = "2") @Nullable Integer riserFloors,
            @Schema(example = "[\"1층\", \"3층\"]") @Nullable List<String> floorPath,
            @Nullable List<FloorTransition> floorTransitions) {
    }

    @Schema(description = "원본 접속으로 확인한 입상 양쪽과 중간 통과 지점")
    public record FloorTransition(FloorStep from, FloorStep to, List<FloorStep> through) {
    }

    public record FloorStep(@Schema(example = "[1000.0, 2000.0]") List<Double> point,
                            @Schema(example = "floor-1") @Nullable String floorId,
                            @Schema(example = "1층") @Nullable String floor) {
    }
}
