package com.latser.analysis;

import com.latser.common.Examples;
import io.swagger.v3.oas.annotations.media.Schema;

import java.util.UUID;

public record AnalysisAccepted(@Schema(example = Examples.ANALYSIS_ID) UUID analysisId, AnalysisState state) {
}
