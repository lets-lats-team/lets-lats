package com.latser.analysis;

import io.swagger.v3.oas.annotations.media.Schema;

@Schema(description = "공사 방식. NEW_ROUTE 신규 경로, REUSE_ROUTE 기존 경로 재사용, REUSE_PIPE 기존 배관 재사용(관경도 SHD 필수), "
        + "REPLACE_AFTER_DEMO 철거 후 교체", enumAsRef = true, example = "NEW_ROUTE")
public enum PipingMode {
    NEW_ROUTE, REUSE_ROUTE, REUSE_PIPE, REPLACE_AFTER_DEMO
}
