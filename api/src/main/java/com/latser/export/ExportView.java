package com.latser.export;

import com.latser.common.Nullable;
import com.latser.common.Examples;
import com.latser.verification.LatsCheckView;
import io.swagger.v3.oas.annotations.media.Schema;

import java.time.Instant;
import java.util.List;
import java.util.UUID;

@Schema(description = "A07 출력 상태와 내려받기 주소. READY 전에는 파일 필드가 null이다. downloadUrl이 만료되면 A07을 다시 불러 새 주소를 받는다. latsChecks는 LATS 실물 검증 기록이고 최근 순이다")
public record ExportView(
        @Schema(example = Examples.EXPORT_ID) UUID exportId,
        @Schema(example = Examples.ANALYSIS_ID) UUID analysisId,
        ExportFormat format,
        ExportState state,
        @Schema(example = Examples.SYSTEM_KEY) String systemKey,
        @Schema(example = "4") int reviewVersion,
        @Schema(example = "1.9.14.0") @Nullable String targetVersion,
        @Schema(example = "OAC-5-1_v4.shd") @Nullable String fileName,
        @Schema(example = Examples.SHA256) @Nullable String sha256,
        @Schema(example = "https://latser-files.s3.ap-northeast-2.amazonaws.com/exports/6c3d5e7f/OAC-5-1_v4.shd?X-Amz-Signature=def456") @Nullable String downloadUrl,
        @Schema(example = "2026-11-26T09:45:00Z") @Nullable Instant downloadExpiresAt,
        @Schema(description = "실패 코드. 알려진 값: RETRY_EXHAUSTED(시도 소진), SHD_READBACK_MISMATCH(생성한 SHD 역읽기 불일치). 새 값이 더해질 수 있다", example = "SHD_READBACK_MISMATCH") @Nullable String errorCode,
        @Schema(example = Examples.TIME) Instant createdAt,
        List<LatsCheckView> latsChecks) {
}
