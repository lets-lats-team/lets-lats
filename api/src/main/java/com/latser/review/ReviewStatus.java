package com.latser.review;

import io.swagger.v3.oas.annotations.media.Schema;

@Schema(description = "검토 상태. 확정은 언제나 담당자다", enumAsRef = true, example = "PENDING")
public enum ReviewStatus {
    PENDING, CONFIRMED, HELD
}
