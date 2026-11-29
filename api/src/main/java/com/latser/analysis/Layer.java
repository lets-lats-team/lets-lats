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
    @Schema(name = "LayerAiCandidate", description = "L1 레이어 역할 후보. AI를 켜지 않았거나 검사(G1~G3)를 통과하지 못하면 null이다")
    public record AiCandidate(
            LayerRole role,
            @Schema(description = "판단 근거로 쓴 원문 글자 예시. textSamples 안에 있는 값이다", example = "[\"ø9.52\"]")
            List<String> evidenceSamples) {
    }
}
