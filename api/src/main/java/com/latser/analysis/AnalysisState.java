package com.latser.analysis;

import io.swagger.v3.oas.annotations.media.Schema;

@Schema(description = "분석 상태", enumAsRef = true, example = "REVIEW")
public enum AnalysisState {
    QUEUED, RUNNING, REVIEW, FAILED
}
