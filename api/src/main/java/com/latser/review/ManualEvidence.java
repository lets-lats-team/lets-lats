package com.latser.review;

import com.latser.common.Nullable;
import com.latser.common.Examples;
import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.NotBlank;

import java.time.Instant;

@Schema(description = "담당자 입력 근거. 서버가 MANUAL 근거로 저장한다")
public record ManualEvidence(
        @Schema(example = "현장 실측 4.9 m") @NotBlank String note,
        @Schema(example = Examples.TIME) @Nullable Instant measuredAt) {
}
