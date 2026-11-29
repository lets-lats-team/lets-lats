package com.latser.analysis;

import io.swagger.v3.oas.annotations.media.Schema;

@Schema(description = "레이어 역할 12종", enumAsRef = true, example = "REFRIGERANT_PIPE")
public enum LayerRole {
    REFRIGERANT_PIPE, DRAIN_PIPE, BRANCH_FITTING, UNIT_LABEL, PIPE_TAG, LEGEND_TABLE,
    DEMOLITION, ROOM_NAME, ARCH_BACKGROUND, ANNOTATION, TITLE_BLOCK, UNKNOWN
}
