package com.latser.verification;

import io.swagger.v3.oas.annotations.media.Schema;

@Schema(description = "검증 단계 결과", enumAsRef = true, example = "PASS")
public enum CheckStepResult {
    PASS, FAIL, SKIPPED
}
