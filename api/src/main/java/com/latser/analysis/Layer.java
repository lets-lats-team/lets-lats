package com.latser.analysis;

import com.latser.common.Nullable;
import io.swagger.v3.oas.annotations.media.Schema;

import java.util.List;
import java.util.Map;

@Schema(description = "도면 레이어 요약. role은 담당자가 정한 역할이고 첫 분석이면 null이다. aiCandidate는 L1 후보다")
public record Layer(
        @Schema(example = "DVM_PIPE") String name,
        @Schema(description = "객체 종류 → 개수", example = "{\"LWPOLYLINE\": 125}") Map<String, Integer> entityCounts,
        @Schema(description = "글자 예시", example = "[\"ø9.52\", \"ø15.88\"]") List<String> textSamples,
        @Nullable LayerRole role,
        @Nullable AiCandidate aiCandidate) {

    /** L1이 낸 역할 후보. 담당자가 A03으로 역할을 정하기 전에는 판독에 쓰지 않는다. */
    @Schema(name = "LayerAiCandidate", description = "L1 레이어 역할 후보. AI를 켜지 않았거나 개체가 없는 레이어거나 "
            + "작업 전체가 막히면(예산, 응답 없음) null이다. HELD는 검사에 걸린 후보라 담당자 확인이 필요하다. "
            + "UNSURE는 AI가 판단할 재료가 없던 레이어이고 대부분 실제로 해당 없음이라 경고로 강조하지 않는다. "
            + "HELD 후보의 role은 항상 UNKNOWN이다. status가 null이면 이 필드가 생기기 전에 만든 분석이고 SURE로 다룬다")
    public record AiCandidate(
            @Schema(description = "AI가 고른 역할. HELD면 UNKNOWN이다") LayerRole role,
            @Schema(description = "판단 근거로 쓴 원문 글자 예시. textSamples 안에 있는 값이다. HELD면 검사에 걸린 값일 수 있다",
                    example = "[\"ø9.52\"]")
            List<String> evidenceSamples,
            @Nullable AiCandidateStatus status,
            @Schema(description = "AI가 쓴 판단 이유 한 문장(80자 이내)", example = "이름 PIPE와 선 개체 125개로 냉매배관으로 봄")
            @Nullable String reason,
            @Schema(description = "HELD일 때 보류 코드. 알려진 값: AI_NO_EVIDENCE(근거 글자가 글자 예시에 없음), "
                    + "AI_OUT_OF_DOMAIN(12종 밖 역할이거나 그 역할에 필요한 개체가 없음), AI_DISAGREE(두 모델이 고른 역할이 다름), "
                    + "AI_NO_RESPONSE(한 모델만 답함), CAD_NO_INDOOR_LINK(AI 후보는 냉매 배관이지만 선이 실내기와 하나도 이어지지 않음), "
                    + "CAD_NO_OUTDOOR_LINK(AI 후보는 냉매 배관이지만 선이 실외기에 하나도 닿지 않음), "
                    + "CAD_MIXED_LAYER(기호표 후보지만 선이 많아 표와 도면 본문이 섞인 레이어로 보임)", example = "AI_OUT_OF_DOMAIN")
            @Nullable String holdCode,
            @Schema(description = "holdCode가 AI_DISAGREE일 때 모델들이 고른 역할. 담당자가 이 중에서 고르거나 다른 역할을 정한다. 그 밖에는 null이다",
                    example = "[\"REFRIGERANT_PIPE\", \"DRAIN_PIPE\"]")
            @Nullable List<LayerRole> disagreedRoles) {
    }
}
