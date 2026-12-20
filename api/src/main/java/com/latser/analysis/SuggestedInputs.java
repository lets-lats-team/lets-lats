package com.latser.analysis;

import com.latser.common.Nullable;
import com.latser.common.Examples;
import io.swagger.v3.oas.annotations.media.Schema;
import io.swagger.v3.oas.annotations.media.ArraySchema;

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
        @Nullable LayerChange layerChange,
        @Nullable Investigation investigation) {

    @Schema(description = "미확정 레이어 또는 배관을 조사한 결과와 도구로 확인한 사실. 제안은 담당자가 선택한다")
    public record Investigation(
            @Schema(example = "LINKS") String kind,
            @Schema(example = "STOPPED") String status,
            @Schema(example = "8") int targetCount,
            @Schema(example = "5") int calls,
            @Schema(example = "0.002") double usd,
            @Schema(example = "12.5") double seconds,
            @Schema(example = "0") int unvisitedCount,
            List<InvestigationStep> steps, List<InvestigationStop> stops,
            @Nullable List<InvestigationRoleProposal> roleProposals,
            @Nullable List<InvestigationLinkProposal> linkProposals) {
    }

    public record InvestigationStep(@Schema(example = "diagram") String tool,
                                    @Schema(example = "계통도 소속을 확인했습니다.") String fact,
                                    @Schema(example = "true") boolean ok,
                                    @Nullable @Schema(example = "P1") String target) {
    }

    public record InvestigationStop(@Schema(example = "PIPE-1 OPEN") String target,
                                    @Schema(example = "도면에서 이어질 위치를 확인해 주세요.") String reason) {
    }

    public record InvestigationRoleProposal(@Schema(example = "IDU") String layer,
                                            LayerRole fromRole, LayerRole role,
                                            @Schema(example = "0") int beforeTrees,
                                            @Schema(example = "1") int afterTrees,
                                            @Schema(example = "0") int beforeIndoor,
                                            @Schema(example = "5") int afterIndoor,
                                            @ArraySchema(schema = @Schema(example = "신설 평면 장비를 확인했습니다.")) List<String> evidence) {
    }

    public record InvestigationLinkProposal(@Schema(example = "AGENT-1234567890abcdef") String candidate,
                                            @ArraySchema(schema = @Schema(example = "계통도 소속과 배관 끝을 검산했습니다.")) List<String> evidence) {
    }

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
