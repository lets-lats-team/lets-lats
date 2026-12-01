package com.latser.auth;

import com.latser.common.Nullable;
import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.NotNull;

/** 형식 검사는 AuthController가 한다(아이디를 소문자로 바꾼 뒤 보고, 비밀번호는 UTF-8 바이트로 잰다). */
@Schema(description = "A12 가입 요청")
public record SignupRequest(
        @Schema(description = "운영자에게 받은 베타 가입 코드. 비었거나 틀리면 403", example = "beta-2026-xxxxxxxx") @Nullable String signupCode,
        @Schema(description = "영문 소문자, 숫자, `.`, `_`, `-`로 4~32자. 앞뒤 공백을 지우고 소문자로 바꿔 저장한다", example = "kim.design") @NotNull String loginId,
        @Schema(description = "10자 이상, UTF-8 72바이트 이하. 공백을 자르지 않는다", example = "correct-horse-battery") @NotNull String password,
        @Schema(description = "표시 이름 1~40자", example = "설계 담당 A") @NotNull String displayName) {
}
