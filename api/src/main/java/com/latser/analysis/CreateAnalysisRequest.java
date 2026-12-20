package com.latser.analysis;

import com.latser.common.Nullable;
import com.latser.common.Examples;
import com.latser.common.Scope;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;
import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.Valid;
import jakarta.validation.constraints.DecimalMin;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotNull;

import java.util.List;
import java.util.Map;
import java.util.UUID;

@Schema(description = "A03 분석 시작. layerRoles가 없으면 레이어 목록과 초기 제안까지만 만들고 REVIEW(stage LAYER_ROLES)로 끝난다. "
        + "pipingMode가 없으면 NEW_ROUTE다. layerRoles는 레이어 이름 → 역할이다. 같은 requestId에 같은 입력이면 기존 분석을 돌려주고 다른 입력이면 409다. "
        + "값이 없는 키(null, 빈 배열, 빈 객체)는 입력 비교에서 빠진다")
public record CreateAnalysisRequest(
        @Schema(description = "도면 문서 ID", example = Examples.DOCUMENT_ID) @NotNull UUID drawingId,
        @Schema(description = "선택 문서 ID(내역서, 시방서, 공고문)", example = "[\"" + Examples.DOCUMENT_ID_2 + "\"]") @Nullable
        List<@NotNull UUID> documentIds,
        @Nullable @Valid Scope scope,
        @Nullable DrawingUnit unit,
        @Schema(description = "축척 분모. 100이면 1/100", example = "100") @Nullable
        @DecimalMin(value = "0", inclusive = false) Double scale,
        @Nullable PipingMode pipingMode,
        @Schema(description = "층 수", example = "4") @Nullable @Min(1) Integer floorCount,
        @Schema(description = "층고(m)", example = "3.6") @Nullable
        @DecimalMin(value = "0", inclusive = false) Double floorHeightM,
        @Schema(description = "분기관 설치 높이(m). 실내기 높이와 함께 입력한다", example = "3.2") @Nullable
        @DecimalMin("0") Double branchHeightM,
        @Schema(description = "실내기 설치 높이(m). 분기관 높이와 함께 입력한다", example = "2.7") @Nullable
        @DecimalMin("0") Double indoorHeightM,
        @Schema(description = "도면의 층 번호별 층고(m). 생략한 층은 공통 층고를 사용한다") @Nullable
        List<@NotNull @Valid FloorHeightInput> floorHeights,
        @Nullable Map<@NotBlank String, @NotNull LayerRole> layerRoles,
        @Schema(description = "문서와 대조할 계통 식별값. 생략하면 도면 전체를 대조한다", example = "[\"" + Examples.SHA256 + "\"]") @Nullable @Size(min = 1)
        List<@NotNull @Pattern(regexp = "[a-f0-9]{64}") String> comparisonSystemKeys,
        @Nullable @Valid TopologyHintsInput topologyHints,
        @Schema(example = Examples.REQUEST_ID) @NotNull UUID requestId) {
}
