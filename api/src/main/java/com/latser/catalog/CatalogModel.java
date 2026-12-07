package com.latser.catalog;

import com.latser.analysis.ElementKind;
import io.swagger.v3.oas.annotations.media.Schema;

@Schema(description = "LATS 1.9.14.0 선택 창에 있는 LG 장비 모델")
public record CatalogModel(
        @Schema(example = "RNW072PA2S") String model,
        ElementKind kind,
        @Schema(description = "제품 이름. modelCandidates의 name과 같다", example = "인공지능 3.0 듀얼베인 카세트 - 일반") String name,
        @Schema(description = "냉방 용량(kW)", example = "7.2") double coolingKw) {
}
