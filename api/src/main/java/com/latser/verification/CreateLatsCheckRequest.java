package com.latser.verification;

import com.latser.common.Nullable;
import com.latser.common.Examples;
import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.Valid;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;

import java.util.Locale;

@Schema(description = "A08 LATS 실물 검증 기록(VERIFIER). SHD 출력이 READY여야 한다")
public record CreateLatsCheckRequest(
        @Schema(description = "검사한 LATS 설치판. 출력의 targetVersion과 같아야 한다", example = "1.9.14.0") @NotBlank String appVersion,
        @Schema(description = "검사한 파일의 SHA-256(16진수 64자). 대소문자를 모두 받고 서버는 소문자로 바꿔 출력 파일과 비교한다",
                example = Examples.SHA256)
        @NotNull @Pattern(regexp = "^[0-9a-fA-F]{64}$") String sha256,
        @Schema(description = "전체 결과. PASS는 네 단계가 모두 PASS일 때만, FAIL은 FAIL인 단계가 있을 때만 받는다")
        @NotNull LatsCheckResult result,
        @NotNull @Valid LatsChecksInput checks,
        @Schema(description = "근거 파일 키(A08A, 시연 뒤)", example = "exports/6c3d5e7f/lats-checks/screen-01.png") @Nullable
        String evidenceKey) {

    /** Windows Get-FileHash는 대문자를 낸다. 비교와 저장은 소문자로 한다. */
    public CreateLatsCheckRequest {
        sha256 = sha256 == null ? null : sha256.toLowerCase(Locale.ROOT);
    }
}
