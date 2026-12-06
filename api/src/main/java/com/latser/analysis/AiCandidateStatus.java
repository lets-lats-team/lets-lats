package com.latser.analysis;

import io.swagger.v3.oas.annotations.media.Schema;

@Schema(description = "L1 후보의 판단 상태. SURE는 근거가 역할을 뒷받침함, UNSURE는 판단할 재료가 부족해 추측함, "
        + "HELD는 검사(G2, G3)에 걸린 후보다", enumAsRef = true, example = "SURE")
public enum AiCandidateStatus {
    SURE, UNSURE, HELD
}
