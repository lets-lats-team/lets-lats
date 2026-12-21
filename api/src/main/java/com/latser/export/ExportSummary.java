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
        @Schema(description = "실패 코드. 알려진 값: "
                + "RETRY_EXHAUSTED(시도 소진), "
                + "WORKER_ERROR(서버 처리 오류. RUNNING이면 다시 돌리는 중이고 3회를 다 쓰면 이 코드로 FAILED), "
                + "SHD_MODEL_UNSUPPORTED(스냅샷의 장비 모델이 카탈로그에 없거나 종류가 다르거나 계열이 섞임), "
                + "SHD_INVALID_SNAPSHOT(스냅샷 구조나 값이 SHD 생성 조건에 어긋남), "
                + "SHD_READBACK_MISMATCH(생성한 SHD 형식 확인이나 역읽기 값이 다름), "
                + "TARGET_VERSION_MISMATCH(출력 대상 LATS 버전이 워커 지원 버전과 다름), "
                + "UNSUPPORTED_EXPORT_FORMAT(지원하지 않는 출력 형식). 새 값이 더해질 수 있다",
                example = "SHD_READBACK_MISMATCH") @Nullable String errorCode,
        @Nullable LatsCheckResult latestLatsCheckResult,
        @Schema(example = Examples.TIME) Instant createdAt,
        @Schema(example = "false") boolean draft,
        @Schema(description = "계통의 마지막 검토 수정 이후 생성한 출력", example = "true") boolean current,
        @Schema(example = Examples.TIME) @Nullable Instant downloadedAt) {
}
