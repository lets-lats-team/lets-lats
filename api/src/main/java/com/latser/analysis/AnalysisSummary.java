package com.latser.analysis;

import com.latser.common.Nullable;
import com.latser.common.Examples;
import com.latser.export.ExportSummary;
import io.swagger.v3.oas.annotations.media.Schema;

import java.time.Instant;
import java.util.List;
import java.util.UUID;

@Schema(description = "분석 요약과 그 분석의 출력 목록")
public record AnalysisSummary(
        @Schema(example = Examples.ANALYSIS_ID) UUID analysisId,
        @Schema(example = Examples.DOCUMENT_ID) UUID drawingId,
        AnalysisState state,
        @Schema(example = "LAYER_ROLES") @Nullable String stage,
        @Schema(example = "RETRY_EXHAUSTED") @Nullable String errorCode,
        @Schema(example = Examples.TIME) Instant createdAt,
        List<ExportSummary> exports) {
}
