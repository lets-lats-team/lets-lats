package com.latser.project;

import com.latser.common.Nullable;
import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;

@Schema(description = "A01 프로젝트(작업) 만들기 요청")
public record CreateProjectRequest(
        @Schema(description = "작업 이름", example = "한신대 예배당 냉난방기 교체") @NotBlank @Size(min = 1, max = 200) String name,
        @Schema(description = "현장 또는 공고 ID", example = "R26BK01381968") @Nullable String externalRef,
        @Schema(description = "AI 외부 전송 동의. 없으면 false", example = "false") @Nullable Boolean aiEnabled) {
}
