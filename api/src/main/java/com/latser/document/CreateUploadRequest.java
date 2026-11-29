package com.latser.document;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;

@Schema(description = "A02A 업로드 주소 요청. 허용 확장자: DRAWING은 dwg, dxf. BOQ는 xlsx, pdf. SPEC, NOTICE는 pdf, hwp, hwpx. "
        + "맞지 않으면 415 UNSUPPORTED_MEDIA_TYPE")
public record CreateUploadRequest(
        @Schema(example = "붙임3_2 도면냉난방설비.dwg") @NotBlank String fileName,
        @Schema(description = "브라우저가 형식을 비워 주면 application/octet-stream을 보낸다. 서버는 확장자와 역할로 판정한다",
                example = "application/octet-stream") @NotBlank String contentType,
        @Schema(description = "바이트 단위 크기", example = "6882107") @NotNull @Min(1) Long fileSize,
        @NotNull DocumentRole role) {
}
