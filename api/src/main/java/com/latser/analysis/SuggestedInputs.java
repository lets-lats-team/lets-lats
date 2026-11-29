package com.latser.analysis;

import com.latser.common.Nullable;
import com.latser.common.Examples;
import io.swagger.v3.oas.annotations.media.Schema;

import java.util.UUID;

@Schema(description = "첫 분석이 찾은 입력 제안. 담당자가 확인한 뒤 A03에 넣는다")
public record SuggestedInputs(
        @Nullable PipingModeSuggestion pipingMode,
        @Nullable FloorCountSuggestion floorCount) {

    public record PipingModeSuggestion(
            PipingMode value,
            @Schema(description = "근거 문구", example = "기존 배관을 재사용한다") String evidenceText,
            @Schema(example = Examples.SOURCE_REF_ID) @Nullable UUID sourceRefId) {
    }

    public record FloorCountSuggestion(
            @Schema(example = "4") int value,
            @Schema(description = "근거 문구", example = "1F, 2F, 3F, R") String evidenceText,
            @Schema(example = Examples.SOURCE_REF_ID) @Nullable UUID sourceRefId) {
    }
}
