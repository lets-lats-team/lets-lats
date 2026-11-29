package com.latser.document;

import com.latser.common.Nullable;
import com.latser.common.Examples;
import com.latser.common.Scope;
import io.swagger.v3.oas.annotations.media.Schema;

import java.time.Instant;
import java.util.UUID;

public record DocumentSummary(
        @Schema(example = Examples.DOCUMENT_ID) UUID documentId,
        DocumentRole role,
        @Schema(example = "붙임3_2 도면냉난방설비.dwg") String fileName,
        @Schema(example = "6882107") long fileSize,
        @Schema(example = "2026.08.28") @Nullable String revisionLabel,
        Scope scope,
        @Schema(example = Examples.TIME) Instant createdAt) {
}
