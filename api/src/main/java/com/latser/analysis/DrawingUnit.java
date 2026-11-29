package com.latser.analysis;

import io.swagger.v3.oas.annotations.media.Schema;

@Schema(description = "담당자가 확정한 도면 길이 단위", enumAsRef = true, example = "MM")
public enum DrawingUnit {
    MM, M
}
