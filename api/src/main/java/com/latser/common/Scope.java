package com.latser.common;

import jakarta.validation.constraints.NotBlank;
import io.swagger.v3.oas.annotations.media.Schema;

import java.util.List;

@Schema(description = "건물과 층 범위")
public record Scope(
        @Schema(description = "건물 이름", example = "교회동") @Nullable String building,
        @Schema(description = "층 목록", example = "[\"1F\", \"2F\", \"3F\"]") @Nullable List<@NotBlank String> floors) {
}
