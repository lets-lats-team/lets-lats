package com.latser.verification;

import com.latser.common.Nullable;
import com.latser.common.Examples;
import com.latser.common.UserRef;
import io.swagger.v3.oas.annotations.media.Schema;

import java.time.Instant;
import java.util.UUID;

@Schema(description = "LATS 실물 검증 기록")
public record LatsCheckView(
        @Schema(example = Examples.LATS_CHECK_ID) UUID latsCheckId,
        UserRef checkedBy,
        @Schema(example = "1.9.14.0") String appVersion,
        LatsCheckResult result,
        @Schema(example = Examples.SHA256) String sha256,
        LatsChecks checks,
        @Schema(example = "exports/6c3d5e7f/lats-checks/screen-01.png") @Nullable String evidenceKey,
        @Schema(example = Examples.TIME) Instant checkedAt) {
}
