package com.latser.analysis;

import io.swagger.v3.oas.annotations.media.Schema;

@Schema(description = "길이 종류. PLANAR 평면 계산, DWG_RECORDED DWG에 기록된 보정값, DESIGN_ACTUAL 설계 실장, "
        + "EQUIVALENT 상당장, FIELD_INPUT 현장과 층고 입력. 종류가 다른 길이는 섞어 합치지 않는다", enumAsRef = true, example = "PLANAR")
public enum LengthKind {
    PLANAR, DWG_RECORDED, DESIGN_ACTUAL, EQUIVALENT, FIELD_INPUT
}
