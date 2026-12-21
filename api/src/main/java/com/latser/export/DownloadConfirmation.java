package com.latser.export;

import com.latser.common.Examples;
import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;

import java.util.UUID;

public record DownloadConfirmation(
        @Schema(example = Examples.SHA256) @NotNull @Pattern(regexp = "^[0-9a-fA-F]{64}$") String sha256,
        @Schema(example = Examples.EXPORT_ID) @NotNull UUID receipt) {
}
