package com.latser.project;

import com.latser.common.Nullable;
import com.latser.analysis.AnalysisState;
import com.latser.common.Examples;
import io.swagger.v3.oas.annotations.media.Schema;

import java.time.Instant;
import java.util.UUID;

@Schema(description = "프로젝트 요약. latestAnalysis는 가장 최근 분석이고 latestDrawing은 가장 최근 등록한 도면이다. 각각 없으면 null이다")
public record ProjectSummary(
        @Schema(example = Examples.PROJECT_ID) UUID projectId,
        @Schema(example = "A동 냉난방기 교체") String name,
        @Schema(example = "SAMPLE-001") @Nullable String externalRef,
        @Schema(example = Examples.TIME) Instant createdAt,
        @Nullable LatestAnalysis latestAnalysis,
        @Nullable LatestDrawing latestDrawing,
        @Nullable ShdProgress shdProgress) {

    @Schema(description = "최신 도면 분석에서 SHD 파일을 수신 확인한 계통 수")
    public record ShdProgress(
            @Schema(example = "5") int targetSystems,
            @Schema(example = "4") int readySystems,
            @Schema(example = "3") int downloadedSystems,
            @Schema(example = "1") int draftDownloadedSystems,
            @Schema(example = "1") int unconnectedSystems,
            @Schema(example = "2") int excludedFragments) {
    }

    public record LatestDrawing(
            @Schema(example = Examples.DOCUMENT_ID) UUID documentId,
            @Schema(example = "도면.dwg") String fileName,
            @Schema(example = "6882107") long fileSize,
            @Schema(example = "2026.08.28") @Nullable String revisionLabel) {
    }

    public record LatestAnalysis(
            @Schema(example = Examples.ANALYSIS_ID) UUID analysisId,
            AnalysisState state,
            @Schema(description = "단계. 알려진 값: LAYER_ROLES", example = "LAYER_ROLES") @Nullable String stage,
            @Schema(description = "실패 코드", example = "RETRY_EXHAUSTED") @Nullable String errorCode,
            @Schema(example = Examples.TIME) Instant createdAt) {
    }
}
