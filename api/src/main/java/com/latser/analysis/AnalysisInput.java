package com.latser.analysis;

import com.latser.common.Nullable;
import com.latser.common.Examples;
import com.latser.common.Scope;
import io.swagger.v3.oas.annotations.media.Schema;

import java.util.List;
import java.util.Map;
import java.util.UUID;

@Schema(description = "이 분석의 고정 입력. 화면이 다음 A03 요청을 다시 만들 때 쓴다. layerRoles는 레이어 이름 → 역할이고 첫 분석이면 null이다")
public record AnalysisInput(
        @Schema(example = Examples.DOCUMENT_ID) UUID drawingId,
        @Schema(example = "[\"" + Examples.DOCUMENT_ID_2 + "\"]") List<UUID> documentIds,
        Scope scope,
        @Nullable DrawingUnit unit,
        @Schema(example = "100") @Nullable Double scale,
        PipingMode pipingMode,
        @Schema(example = "4") @Nullable Integer floorCount,
        @Schema(example = "3.6") @Nullable Double floorHeightM,
        @Schema(example = "3.2") @Nullable Double branchHeightM,
        @Schema(example = "2.7") @Nullable Double indoorHeightM,
        @Nullable List<FloorHeightInput> floorHeights,
        @Nullable
        Map<String, LayerRole> layerRoles,
        @Nullable
        TopologyHints topologyHints,
        @Schema(example = "[\"" + Examples.SHA256 + "\"]") @Nullable List<String> comparisonSystemKeys) {
}
