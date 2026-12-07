package com.latser.review;

import com.fasterxml.jackson.annotation.JsonSubTypes;
import com.fasterxml.jackson.annotation.JsonTypeInfo;
import com.latser.common.Examples;
import com.latser.common.Nullable;
import io.swagger.v3.oas.annotations.media.DiscriminatorMapping;
import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.Valid;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Null;

import java.util.List;
import java.util.UUID;

/**
 * 항목 하나의 변경. action으로 나눠 value 규칙을 스키마에 담는다.
 * EDIT은 value가 필수이고 CONFIRM은 선택이다(없으면 기존 채택값이나 원본값). HOLD에는 value가 없다.
 */
@JsonTypeInfo(use = JsonTypeInfo.Id.NAME, property = "action")
@JsonSubTypes({
        @JsonSubTypes.Type(value = ReviewChange.Edit.class, name = "EDIT"),
        @JsonSubTypes.Type(value = ReviewChange.Confirm.class, name = "CONFIRM"),
        @JsonSubTypes.Type(value = ReviewChange.Hold.class, name = "HOLD")})
@Schema(description = "항목 하나의 변경. action으로 구분한다",
        oneOf = {ReviewChange.Edit.class, ReviewChange.Confirm.class, ReviewChange.Hold.class},
        discriminatorProperty = "action",
        discriminatorMapping = {
                @DiscriminatorMapping(value = "EDIT", schema = ReviewChange.Edit.class),
                @DiscriminatorMapping(value = "CONFIRM", schema = ReviewChange.Confirm.class),
                @DiscriminatorMapping(value = "HOLD", schema = ReviewChange.Hold.class)})
public sealed interface ReviewChange {

    UUID itemId();

    String reason();

    List<UUID> sourceRefIds();

    ManualEvidence manualEvidence();

    @Schema(name = "EditReviewChange", description = "값 수정. status는 PENDING으로 남고 확정은 따로 한다")
    record Edit(
            @Schema(example = Examples.REVIEW_ITEM_ID) @NotNull UUID itemId,
            @NotNull @Valid ReviewValue value,
            @Schema(example = "현장 실측값으로 수정") @NotBlank String reason,
            @Schema(example = "[\"" + Examples.SOURCE_REF_ID + "\"]") @Nullable List<@NotNull UUID> sourceRefIds,
            @Nullable @Valid ManualEvidence manualEvidence) implements ReviewChange {
    }

    @Schema(name = "ConfirmReviewChange", description = "확정. value가 있으면 그 값으로, 없으면 채택값이나 원본값으로 확정한다")
    record Confirm(
            @Schema(example = Examples.REVIEW_ITEM_ID) @NotNull UUID itemId,
            @Nullable @Valid ReviewValue value,
            @Schema(example = "현장 실측값으로 확정") @NotBlank String reason,
            @Schema(example = "[\"" + Examples.SOURCE_REF_ID + "\"]") @Nullable List<@NotNull UUID> sourceRefIds,
            @Nullable @Valid ManualEvidence manualEvidence) implements ReviewChange {
    }

    @Schema(name = "HoldReviewChange", description = "보류. reason을 보류 사유로 남긴다. value는 보내지 않는다")
    record Hold(
            @Schema(example = Examples.REVIEW_ITEM_ID) @NotNull UUID itemId,
            // 서버는 모르는 속성을 무시한다. 그래서 value를 따로 받아 값이 있으면 400으로 거부한다. 계약 문서에는 넣지 않는다
            @Schema(hidden = true) @Null(message = "HOLD에는 value를 넣지 않습니다.") Object value,
            @Schema(example = "현장 확인 전") @NotBlank String reason,
            @Schema(example = "[\"" + Examples.SOURCE_REF_ID + "\"]") @Nullable List<@NotNull UUID> sourceRefIds,
            @Nullable @Valid ManualEvidence manualEvidence) implements ReviewChange {
    }
}
