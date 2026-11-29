package com.latser.export;

import io.swagger.v3.oas.annotations.media.Schema;

@Schema(description = "출력 형식. LATS에 넘기는 형식은 SHD 하나다", enumAsRef = true, example = "SHD")
public enum ExportFormat {
    CSV, PDF, SHD
}
