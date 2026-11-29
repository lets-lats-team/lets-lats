package com.latser.review;

import com.latser.common.Nullable;
import com.latser.common.Examples;
import com.latser.common.UserRef;
import io.swagger.v3.oas.annotations.media.Schema;

import java.time.Instant;
import java.util.List;
import java.util.UUID;

@Schema(description = "검토 항목. original은 원본 판독값, adopted는 채택한 값이다. elementId로 미리보기 요소와 N:1로 연결한다")
public record ReviewItem(
        @Schema(example = Examples.REVIEW_ITEM_ID) UUID itemId,
        @Schema(example = Examples.SYSTEM_KEY) @Nullable String systemKey,
        @Schema(example = "OAC-5-1:seg-12:length") String targetKey,
        @Schema(example = "seg-12") @Nullable String elementId,
        ReviewItemKind kind,
        ReviewStatus status,
        @Nullable Verdict verdict,
        ReviewValue original,
        @Nullable ReviewValue adopted,
        @Schema(description = "보류 코드. 알려진 값: AI_NO_RESPONSE, AI_UNREADABLE, AI_DISAGREE, AI_NO_EVIDENCE, AI_NOT_ATTACHED, "
                + "AI_OUT_OF_DOMAIN, AI_CONFLICT, AI_BUDGET, AI_DISABLED, USER_HELD. 새 값이 더해질 수 있다",
                example = "USER_HELD") @Nullable String holdCode,
        @Schema(description = "마지막 HOLD 이력의 사유", example = "입상 위치 현장 확인 필요") @Nullable String holdReason,
        @Schema(description = "SHD에 꼭 들어가야 하는 값", example = "true") boolean shdRequired,
        List<SourceRef> sourceRefs,
        @Nullable Revision lastRevision) {

    @Schema(description = "마지막 수정 이력")
    public record Revision(
            @Schema(example = "3") int revisionNo,
            UserRef changedBy,
            @Schema(example = "현장 실측값으로 수정") String reason,
            @Schema(example = Examples.TIME) Instant changedAt) {
    }
}
