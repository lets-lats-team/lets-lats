package com.latser.verification;

import io.swagger.v3.oas.annotations.media.Schema;

@Schema(description = "LATS 실물 검증 결과", enumAsRef = true, example = "PASS")
public enum LatsCheckResult {
    PASS, FAIL
}
