package com.latser.project;

import com.latser.common.Nullable;
import io.swagger.v3.oas.annotations.media.Schema;

import java.util.List;

@Schema(description = "A10 프로젝트 목록 한 쪽. 최근에 만든 순서다")
public record ProjectPage(
        List<ProjectSummary> items,
        @Schema(description = "다음 쪽 커서. 마지막 쪽이면 null", example = "eyJjcmVhdGVkQXQiOiIyMDI2LTExLTI2In0") @Nullable String nextCursor) {
}
