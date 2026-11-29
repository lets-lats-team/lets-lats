package com.latser.project;

import com.latser.common.Nullable;
import com.latser.analysis.AnalysisState;
import com.latser.common.Examples;
import io.swagger.v3.oas.annotations.media.Schema;

import java.time.Instant;
import java.util.UUID;

@Schema(description = "프로젝트 요약. latestAnalysis는 가장 최근 분석이고 분석이 없으면 null이다")
public record ProjectSummary(
        @Schema(example = Examples.PROJECT_ID) UUID projectId,
        @Schema(example = "한신대 예배당 냉난방기 교체") String name,
        @Schema(example = "R26BK01381968") @Nullable String externalRef,
        @Schema(example = Examples.TIME) Instant createdAt,
        @Nullable LatestAnalysis latestAnalysis) {

    public record LatestAnalysis(
            @Schema(example = Examples.ANALYSIS_ID) UUID analysisId,
            AnalysisState state,
            @Schema(description = "단계. 알려진 값: LAYER_ROLES", example = "LAYER_ROLES") @Nullable String stage,
            @Schema(description = "실패 코드", example = "RETRY_EXHAUSTED") @Nullable String errorCode,
            @Schema(example = Examples.TIME) Instant createdAt) {
    }
}
