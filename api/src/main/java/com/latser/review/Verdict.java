package com.latser.review;

import io.swagger.v3.oas.annotations.media.Schema;

@Schema(description = "문서 대조 판정", enumAsRef = true, example = "DIFFERENT")
public enum Verdict {
    MATCH, DIFFERENT, CONDITION_UNMET, NOT_COMPARABLE
}
