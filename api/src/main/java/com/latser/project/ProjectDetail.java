package com.latser.project;

import com.latser.common.Nullable;
import com.latser.analysis.AnalysisSummary;
import com.latser.common.Examples;
import com.latser.document.DocumentSummary;
import io.swagger.v3.oas.annotations.media.Schema;

import java.time.Instant;
import java.util.List;
import java.util.UUID;

@Schema(description = "A11 프로젝트 상세. 등록 문서, 분석, 분석별 출력을 한 번에 준다")
public record ProjectDetail(
        @Schema(example = Examples.PROJECT_ID) UUID projectId,
        @Schema(example = "한신대 예배당 냉난방기 교체") String name,
        @Schema(example = "R26BK01381968") @Nullable String externalRef,
        @Schema(example = "false") boolean aiEnabled,
        @Schema(example = Examples.TIME) Instant createdAt,
        List<DocumentSummary> documents,
        List<AnalysisSummary> analyses) {
}
