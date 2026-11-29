package com.latser.analysis;

import com.latser.common.ErrorResponses;
import com.latser.common.Examples;
import com.latser.common.NotImplementedException;
import com.latser.review.ReviewStatus;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.Parameter;
import jakarta.validation.Valid;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;

import java.util.UUID;

import static com.latser.common.ErrorCode.ANALYSIS_NOT_READY;
import static com.latser.common.ErrorCode.BACKGROUND_NOT_FOUND;
import static com.latser.common.ErrorCode.FORBIDDEN;
import static com.latser.common.ErrorCode.IDEMPOTENCY_CONFLICT;
import static com.latser.common.ErrorCode.NOT_FOUND;
import static com.latser.common.ErrorCode.UNAUTHENTICATED;
import static com.latser.common.ErrorCode.VALIDATION_FAILED;

@RestController
class AnalysisController {

    @Operation(summary = "A03 분석 시작")
    @PostMapping(value = "/api/projects/{projectId}/analyses", consumes = MediaType.APPLICATION_JSON_VALUE)
    @ResponseStatus(HttpStatus.ACCEPTED)
    @ErrorResponses({VALIDATION_FAILED, UNAUTHENTICATED, FORBIDDEN, NOT_FOUND, IDEMPOTENCY_CONFLICT})
    AnalysisAccepted createAnalysis(@Parameter(example = Examples.PROJECT_ID) @PathVariable UUID projectId,
                                    @Valid @RequestBody CreateAnalysisRequest request) {
        throw new NotImplementedException();
    }

    @Operation(summary = "A04 분석 상태와 결과",
            description = "systemKey가 있으면 그 계통의 모든 검토 항목과 계통에 속하지 않은 항목, 그 계통의 preview를 준다. "
                    + "없으면 systems, layers, 계통에 속하지 않은 항목만 주고 preview는 null이다.")
    @GetMapping("/api/analyses/{analysisId}")
    @ErrorResponses({VALIDATION_FAILED, UNAUTHENTICATED, FORBIDDEN, NOT_FOUND})
    AnalysisView getAnalysis(
            @Parameter(example = Examples.ANALYSIS_ID) @PathVariable UUID analysisId,
            @Parameter(description = "계통 키", example = Examples.SYSTEM_KEY) @RequestParam(required = false) String systemKey,
            @Parameter(description = "검토 상태로 거르기", example = "HELD") @RequestParam(required = false) ReviewStatus status,
            @Parameter(description = "이전 응답의 nextCursor", example = "eyJpdGVtIjoxMDB9") @RequestParam(required = false) String cursor,
            @Parameter(description = "검토 항목 한 쪽 개수(1~200)", example = "100")
            @RequestParam(defaultValue = "100") @Min(1) @Max(200) int limit) {
        throw new NotImplementedException();
    }

    @Operation(summary = "A04A 미리보기 배경(건축 선)", description = "preview.hasBackground가 false면 부르지 않는다.")
    @GetMapping("/api/analyses/{analysisId}/background")
    @ErrorResponses({UNAUTHENTICATED, FORBIDDEN, NOT_FOUND, BACKGROUND_NOT_FOUND, ANALYSIS_NOT_READY})
    PreviewBackground getBackground(@Parameter(example = Examples.ANALYSIS_ID) @PathVariable UUID analysisId) {
        throw new NotImplementedException();
    }
}
