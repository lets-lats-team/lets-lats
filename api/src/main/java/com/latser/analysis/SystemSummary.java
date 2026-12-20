package com.latser.analysis;

import com.latser.common.Nullable;
import com.latser.common.Examples;
import io.swagger.v3.oas.annotations.media.Schema;

import java.util.List;

@Schema(description = "실외기 계통 요약. lengthSummaries는 길이 종류별 합계다(종류가 다른 길이는 합치지 않는다)")
public record SystemSummary(
        @Schema(example = Examples.SYSTEM_KEY) String systemKey,
        @Schema(example = "OAC-5-1") @Nullable String outdoorUnitTag,
        @Schema(description = "도면과 구성 장비가 같은 계통을 다시 대조할 때 쓰는 식별값", example = Examples.SHA256) @Nullable String comparisonKey,
        @Schema(example = "12") int indoorUnitCount,
        @Schema(example = "21") int segmentCount,
        List<LengthSummary> lengthSummaries,
        @Schema(description = "최장 실장(m)", example = "53.6") @Nullable Double maxActualLengthM,
        @Schema(example = "8") int pendingCount,
        @Schema(example = "1") int heldCount,
        @Schema(description = "확정하지 않은 SHD 필수 항목 수. 0이어야 SHD를 요청할 수 있다", example = "5")
        int shdRequiredUnconfirmedCount,
        @Schema(example = "[\"1층\", \"3층\"]") List<String> floorNames) {

    public record LengthSummary(
            LengthKind lengthKind,
            @Schema(example = "21") int segmentCount,
            @Schema(example = "109.4") double totalLengthM) {
    }
}
