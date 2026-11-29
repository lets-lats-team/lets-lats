package com.latser.analysis;

import com.latser.common.Nullable;
import com.latser.common.Examples;
import com.latser.review.ReviewItem;
import io.swagger.v3.oas.annotations.media.Schema;

import java.util.List;
import java.util.UUID;

@Schema(description = "A04 분석 상태와 결과. REVIEW 전이면 목록은 비어 있다. preview, systems, layers는 첫 쪽(cursor 없음)에만 채운다")
public record AnalysisView(
        @Schema(example = Examples.ANALYSIS_ID) UUID analysisId,
        @Schema(example = Examples.PROJECT_ID) UUID projectId,
        AnalysisState state,
        @Schema(description = "단계. 알려진 값: LAYER_ROLES(레이어 역할 지정 대기). 새 값이 더해질 수 있다", example = "LAYER_ROLES") @Nullable String stage,
        @Schema(description = "실패 코드. 알려진 값: RETRY_EXHAUSTED, OPTIONAL_DOC_FAILED(REVIEW에서 선택 문서만 실패), "
                + "USER_FILE_REQUIRED. 새 값이 더해질 수 있다", example = "OPTIONAL_DOC_FAILED") @Nullable String errorCode,
        @Schema(description = "현재 시도 번호", example = "1") int attemptNo,
        @Schema(description = "최대 시도 횟수. 3으로 고정", example = "3", minimum = "3", maximum = "3") int maxAttempts,
        @Schema(example = "3") int reviewVersion,
        @Schema(description = "문서 대조가 반영된 검토 버전. reviewVersion보다 작으면 재대조 중이다", example = "3") int compareVersion,
        AnalysisInput input,
        List<Layer> layers,
        @Nullable SuggestedInputs suggestedInputs,
        List<SystemSummary> systems,
        List<ReviewItem> reviewItems,
        @Schema(description = "reviewItems 다음 쪽 커서. 마지막 쪽이면 null", example = "eyJpdGVtIjoxMDB9") @Nullable String nextCursor,
        @Nullable Preview preview) {
}
