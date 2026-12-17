package com.latser.common;

import com.latser.review.ReviewItemKind;
import com.latser.review.ReviewStatus;
import io.swagger.v3.oas.annotations.media.Schema;

import java.util.List;
import java.util.UUID;

/**
 * 모든 오류 응답의 본문(RFC 9457 + code). 문서용 스키마이고 실제 응답은 ProblemDetail로 만든다.
 * 확장 필드는 해당 code일 때만 있다.
 */
@Schema(description = "오류 응답. 화면은 code로 분기한다. 확장 필드는 해당 code일 때만 있다. errors는 VALIDATION_FAILED의 잘못된 필드, "
        + "items는 SHD_REQUIRED_UNCONFIRMED의 확정하지 않은 SHD 필수 항목이나 SHD_MODEL_UNSUPPORTED의 출력 불가 장비 또는 SHD_DRAFT_CONFIRMATION_REQUIRED의 초안 확인 대상이다.")
public record Problem(
        @Schema(description = "오류 종류 URI", example = "about:blank") String type,
        @Schema(description = "상태 코드 이름", example = "Conflict") String title,
        @Schema(description = "HTTP 상태 코드", example = "409") int status,
        @Schema(description = "사람이 읽는 설명", example = "다른 화면에서 먼저 저장했습니다. 최신 검토 버전으로 다시 불러오세요.") String detail,
        @Schema(description = "요청 경로", example = "/api/analyses/3f0c2a4e-8d1b-4c3e-9a57-2b6d8e1f4a90/reviews") String instance,
        // 알려진 값 목록은 OpenApiConfig가 ErrorCode에서 만들어 설명에 넣는다
        @Schema(description = "오류 코드", example = "REVIEW_VERSION_CONFLICT") String code,
        @Nullable List<FieldError> errors,
        @Schema(description = "REVIEW_VERSION_CONFLICT: 현재 검토 버전", example = "4") @Nullable Integer currentReviewVersion,
        @Schema(description = "ANALYSIS_NOT_READY, EXPORT_NOT_CHECKABLE: 현재 상태", example = "RUNNING") @Nullable String currentState,
        @Schema(description = "UNSUPPORTED_MEDIA_TYPE: 허용 확장자", example = "[\"dwg\", \"dxf\"]") @Nullable List<String> allowedExtensions,
        @Nullable List<UnconfirmedItem> items,
        @Schema(description = "TARGET_VERSION_MISMATCH: 출력의 대상 버전", example = "1.9.14.0") @Nullable String expectedVersion) {

    @Schema(description = "잘못된 필드")
    public record FieldError(
            @Schema(description = "필드 경로", example = "items[0].value") String field,
            @Schema(description = "설명", example = "EDIT에는 value가 필요합니다.") String message) {
    }

    @Schema(description = "SHD 출력을 막은 검토 항목")
    public record UnconfirmedItem(
            @Schema(example = Examples.REVIEW_ITEM_ID) UUID itemId,
            @Schema(example = "OAC-1:seg-12:length") String targetKey,
            ReviewItemKind kind,
            ReviewStatus status,
            @Schema(example = "USER_HELD") @Nullable String holdCode) {
    }
}
