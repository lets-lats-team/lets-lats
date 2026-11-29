package com.latser.analysis;

import io.swagger.v3.oas.annotations.media.Schema;

@Schema(description = "미리보기 요소 종류", enumAsRef = true, example = "PIPE_SEGMENT")
public enum ElementKind {
    PIPE_SEGMENT, OUTDOOR_UNIT, INDOOR_UNIT, BRANCH_FITTING, RISER
}
