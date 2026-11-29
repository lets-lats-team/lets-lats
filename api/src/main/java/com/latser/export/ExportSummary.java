package com.latser.export;

import com.latser.common.Nullable;
import com.latser.common.Examples;
import com.latser.verification.LatsCheckResult;
import io.swagger.v3.oas.annotations.media.Schema;

import java.time.Instant;
import java.util.UUID;

@Schema(description = "출력 요약(UI-04 출력 표 한 행). latestLatsCheckResult는 가장 최근 LATS 실물 검증 결과이고 검증 전이면 null이다")
public record ExportSummary(
        @Schema(example = Examples.EXPORT_ID) UUID exportId,
        ExportFormat format,
        ExportState state,
        @Schema(example = Examples.SYSTEM_KEY) String systemKey,
        @Schema(example = "4") int reviewVersion,
        @Schema(example = "1.9.14.0") @Nullable String targetVersion,
        @Schema(example = Examples.SHA256) @Nullable String sha256,
        @Schema(description = "실패 코드. 알려진 값: RETRY_EXHAUSTED(시도 소진), SHD_READBACK_MISMATCH(생성한 SHD 역읽기 불일치). 새 값이 더해질 수 있다", example = "SHD_READBACK_MISMATCH") @Nullable String errorCode,
        @Nullable LatsCheckResult latestLatsCheckResult,
        @Schema(example = Examples.TIME) Instant createdAt) {
}
