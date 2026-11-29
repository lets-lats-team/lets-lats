package com.latser.export;

import io.swagger.v3.oas.annotations.media.Schema;

@Schema(description = "출력 생성 상태. READY는 파일 생성 완료이고 LATS 가져오기 검증(A08)과는 별개다", enumAsRef = true, example = "READY")
public enum ExportState {
    QUEUED, RUNNING, READY, FAILED
}
