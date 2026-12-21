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
        @Schema(description = "개별 정격값을 확인해야 하는 SHD 초안", example = "false") boolean draft,
        @Schema(description = "계통의 마지막 검토 수정 이후 생성한 출력", example = "true") boolean current,
        @Schema(example = "OAC-5-1_v4.shd") @Nullable String fileName,
        @Schema(example = Examples.SHA256) @Nullable String sha256,
        @Schema(example = "https://storage.example.invalid/exports/6c3d5e7f/OAC-5-1_v4.shd?X-Amz-Signature=EXAMPLE") @Nullable String downloadUrl,
        @Schema(example = "2026-11-26T09:45:00Z") @Nullable Instant downloadExpiresAt,
        @Schema(description = "파일 수신을 확인한 첫 시각", example = Examples.TIME) @Nullable Instant downloadedAt,
        @Schema(description = "실패 코드. 알려진 값: "
                + "RETRY_EXHAUSTED(시도 소진), "
                + "WORKER_ERROR(서버 처리 오류. RUNNING이면 다시 돌리는 중이고 3회를 다 쓰면 이 코드로 FAILED), "
                + "SHD_MODEL_UNSUPPORTED(스냅샷의 장비 모델이 카탈로그에 없거나 종류가 다르거나 계열이 섞임), "
                + "SHD_INVALID_SNAPSHOT(스냅샷 구조나 값이 SHD 생성 조건에 어긋남), "
                + "SHD_READBACK_MISMATCH(생성한 SHD 형식 확인이나 역읽기 값이 다름), "
                + "TARGET_VERSION_MISMATCH(출력 대상 LATS 버전이 워커 지원 버전과 다름), "
                + "UNSUPPORTED_EXPORT_FORMAT(지원하지 않는 출력 형식). 새 값이 더해질 수 있다",
                example = "SHD_READBACK_MISMATCH") @Nullable String errorCode,
        @Schema(example = Examples.TIME) Instant createdAt,
        List<LatsCheckView> latsChecks) {
}
