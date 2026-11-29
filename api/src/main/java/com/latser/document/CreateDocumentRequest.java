package com.latser.document;

import com.latser.common.Nullable;
import com.latser.common.Examples;
import com.latser.common.Scope;
import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.Valid;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;

import java.util.UUID;

@Schema(description = "A02 업로드한 파일을 문서로 등록. 같은 requestId에 같은 입력이면 기존 문서를 돌려준다")
public record CreateDocumentRequest(
        @Schema(example = Examples.OBJECT_KEY) @NotBlank String objectKey,
        @Schema(example = "붙임3_2 도면냉난방설비.dwg") @NotBlank String fileName,
        @NotNull DocumentRole role,
        @Schema(description = "개정 표시", example = "2026.08.28") @Nullable String revisionLabel,
        @Nullable @Valid Scope scope,
        @Schema(example = Examples.REQUEST_ID) @NotNull UUID requestId) {
}
