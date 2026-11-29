package com.latser.review;

import io.swagger.v3.oas.annotations.media.Schema;

public record ReviewSaved(@Schema(description = "새 검토 버전", example = "4") int reviewVersion) {
}
