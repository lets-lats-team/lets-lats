package com.latser.auth;

import com.latser.common.Examples;
import io.swagger.v3.oas.annotations.media.Schema;

import java.util.UUID;

@Schema(description = "A13, A15 로그인한 사용자")
public record CurrentUser(
        @Schema(example = Examples.USER_ID) UUID userId,
        @Schema(description = "로그인 아이디(소문자)", example = "sample.design") String loginId,
        @Schema(description = "화면 머리에 보이는 이름", example = "설계 담당 A") String displayName,
        @Schema(description = "USER는 작업 담당, VERIFIER는 검증 담당", example = "USER") Role role) {
}
