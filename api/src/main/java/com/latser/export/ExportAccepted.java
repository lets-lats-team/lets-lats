package com.latser.export;

import com.latser.common.Examples;
import io.swagger.v3.oas.annotations.media.Schema;

import java.util.UUID;

public record ExportAccepted(@Schema(example = Examples.EXPORT_ID) UUID exportId, ExportState state) {
}
