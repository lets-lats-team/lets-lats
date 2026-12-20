package com.latser.analysis;

import com.latser.common.Nullable;
import com.latser.common.Examples;
import io.swagger.v3.oas.annotations.media.Schema;

import java.util.UUID;
import java.util.List;

@Schema(description = "분석에서 찾은 입력 제안. 담당자가 확인한 뒤 A03에 넣는다")
public record SuggestedInputs(
        @Nullable PipingModeSuggestion pipingMode,
        @Nullable FloorCountSuggestion floorCount,
        @Nullable List<FloorHeightSuggestion> floorHeights,
        @Nullable InstallationHeightSuggestion branchHeight,
        @Nullable InstallationHeightSuggestion indoorHeight,
        @Nullable List<CeilingNote> ceilingNotes,
        @Nullable LayerChange layerChange) {

    public record FloorHeightSuggestion(
            @Schema(example = "2") int level,
            @Schema(example = "2층") String floor,
            @Schema(example = "3.5") @Nullable Double heightM,
            @Nullable FloorHeightInput.Source source,
            @Schema(example = "LATS 장비의 층 기준 높이 차") @Nullable String evidenceText) {
    }

    public record InstallationHeightSuggestion(
            @Schema(example = "2.7") double heightM,
            FloorHeightInput.Source source,
            @Schema(example = "LATS 장비 설치 높이 일치") String evidenceText) {
    }

    public record CeilingNote(
            @Schema(example = "2층") @Nullable String floor,
            @Schema(example = "CH:2700") String text) {
    }

    @Schema(description = "레이어 역할 하나를 바꿔 비교한 완성 계통 수와 그 계통에 연결된 실내기 수")
    public record LayerChange(
            @Schema(example = "IDU") String layer,
            @Schema(example = "UNKNOWN") LayerRole fromRole,
            @Schema(example = "UNIT_LABEL") LayerRole role,
            @Schema(example = "0") int beforeTrees,
            @Schema(example = "2") int afterTrees,
            @Schema(example = "0") int beforeIndoor,
            @Schema(example = "23") int afterIndoor) {
    }

    public record PipingModeSuggestion(
            PipingMode value,
            @Schema(description = "근거 문구", example = "기존 배관을 재사용한다") String evidenceText,
            @Schema(example = Examples.SOURCE_REF_ID) @Nullable UUID sourceRefId) {
    }

    public record FloorCountSuggestion(
            @Schema(description = "도면 글자에서 찾은 지상 층의 개수. 지하와 옥상은 세지 않는다", example = "3") int value,
            @Schema(description = "근거 문구. 찾은 층 표기를 지하, 지상, 옥상 순서로 잇는다", example = "1F, 2F, 3F, RF") String evidenceText,
            @Schema(example = Examples.SOURCE_REF_ID) @Nullable UUID sourceRefId) {
    }
}
