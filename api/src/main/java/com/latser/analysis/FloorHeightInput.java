package com.latser.analysis;

import com.latser.common.Nullable;
import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.DecimalMin;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;

public record FloorHeightInput(
        @Schema(example = "2") @NotNull Integer level,
        @Schema(example = "2층") @NotBlank String floor,
        @Schema(example = "3.5") @NotNull @DecimalMin(value = "0", inclusive = false) Double heightM,
        @Nullable Source source) {
    @Schema(example = "LATS")
    public enum Source { LATS, DRAWING, COPIED, MANUAL }
}
