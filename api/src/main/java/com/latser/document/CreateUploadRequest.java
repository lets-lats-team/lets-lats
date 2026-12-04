package com.latser.document;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;

@Schema(description = "A02A 업로드 주소 요청. 허용 확장자: DRAWING은 dwg, dxf. BOQ는 xlsx, pdf. SPEC, NOTICE는 pdf, hwp, hwpx. "
        + "맞지 않으면 415 UNSUPPORTED_MEDIA_TYPE")
public record CreateUploadRequest(
        @Schema(example = "붙임3_2 도면냉난방설비.dwg") @NotBlank String fileName,
        @Schema(description = "브라우저가 형식을 비워 주면 application/octet-stream을 보낸다. 서버는 확장자와 역할로 판정한다",
                example = "application/octet-stream") @NotBlank String contentType,
        @Schema(description = "바이트 단위 크기. 50 MiB 이하. 서명 PUT 본문은 이 크기와 같아야 한다", example = "6882107")
        @NotNull @Min(1) @Max(CreateUploadRequest.MAX_UPLOAD_BYTES) Long fileSize,
        @NotNull DocumentRole role) {

    /** A02A 요청 크기와 A02에서 S3로 확인한 크기의 상한. 워커가 파일 전체를 읽어 변환하므로 서버 메모리에 맞춰 둔다 */
    public static final long MAX_UPLOAD_BYTES = 50L * 1024 * 1024;
}
