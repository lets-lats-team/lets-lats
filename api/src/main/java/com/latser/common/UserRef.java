package com.latser.common;

import io.swagger.v3.oas.annotations.media.Schema;

import java.util.UUID;

@Schema(description = "화면에 표시할 사용자")
public record UserRef(
        @Schema(example = Examples.USER_ID) UUID userId,
        @Schema(description = "표시 이름", example = "설계 담당 A") String displayName) {
}
