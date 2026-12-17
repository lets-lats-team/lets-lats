package com.latser.auth;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotEmpty;

@Schema(description = "A13 로그인 요청")
public record LoginRequest(
        @Schema(description = "로그인 아이디. 앞뒤 공백을 지우고 소문자로 바꿔 찾는다", example = "sample.design") @NotBlank String loginId,
        @Schema(description = "공백을 자르지 않는다", example = "example-password-only") @NotEmpty String password) {
}
