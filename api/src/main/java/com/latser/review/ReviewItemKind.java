package com.latser.review;

import io.swagger.v3.oas.annotations.media.Schema;

@Schema(description = "검토 항목 종류. CAD_VALUE 도면 판독값, COMPARISON 문서 대조, LEGEND 기호표", enumAsRef = true, example = "CAD_VALUE")
public enum ReviewItemKind {
    CAD_VALUE, COMPARISON, LEGEND
}
