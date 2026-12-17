package com.latser.catalog;

import com.latser.analysis.ElementKind;
import com.latser.common.Nullable;
import io.swagger.v3.oas.annotations.media.Schema;

@Schema(description = "LATS 1.9.14.0 선택 창에 있는 LG 장비 모델")
public record CatalogModel(
        @Schema(example = "RNW072PA2S") String model,
        ElementKind kind,
        @Schema(description = "카탈로그의 제품 형식", example = "천장형 카세트 4Way 듀얼베인") @Nullable String typeName,
        @Schema(description = "제품 이름. modelCandidates의 name과 같다", example = "인공지능 3.0 듀얼베인 카세트 - 일반") String name,
        @Schema(description = "냉방 용량(kW)", example = "7.2") double coolingKw,
        @Schema(description = "난방 용량(kW)", example = "39.2") @Nullable Double heatingKw,
        @Schema(description = "상과 선 수, 전압, 주파수", example = "3/4/380/60") @Nullable String powerSupply,
        @Schema(example = "R410A") @Nullable String refrigerant,
        @Schema(example = "20") @Nullable Integer maxIndoor,
        @Schema(example = "0.5") @Nullable Double minRatio,
        @Schema(example = "1.3") @Nullable Double maxRatio,
        @Schema(description = "LATS 제품 시리즈. 실외기만 있고 실내기는 시리즈가 없어 null이다", example = "SUPER 5") @Nullable String series,
        @Schema(description = "사용자 동의 후 SHD 초안으로 출력할 수 있는 모델", example = "true") @Nullable Boolean shdDraft,
        @Schema(description = "추가 동의 없이 SHD로 출력할 수 있는 검증 완료 모델", example = "true") boolean shdVerified) {
}
