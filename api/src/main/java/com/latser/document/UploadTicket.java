package com.latser.document;

import com.latser.common.Examples;
import io.swagger.v3.oas.annotations.media.Schema;

import java.time.Instant;
import java.util.Map;

@Schema(description = "A02A 서명 업로드 주소. 화면은 headers를 모두 그대로 붙여 uploadUrl에 PUT한다. "
        + "본문은 A02A에 보낸 fileSize와 같은 바이트를 한 번에 보낸다(chunked 전송 불가). 크기나 형식이 다르면 S3가 403을 돌려준다")
public record UploadTicket(
        @Schema(example = Examples.OBJECT_KEY) String objectKey,
        @Schema(example = "https://latser-files.s3.ap-northeast-2.amazonaws.com/projects/0b7c1d2e/uploads/drawing-01.dwg?X-Amz-Signature=abc123")
        String uploadUrl,
        @Schema(allowableValues = "PUT", example = "PUT") String method,
        @Schema(description = "PUT에 붙일 헤더(이름 → 값)", example = "{\"Content-Type\": \"application/octet-stream\"}")
        Map<String, String> headers,
        @Schema(example = "2026-11-26T09:45:00Z") Instant expiresAt) {
}
