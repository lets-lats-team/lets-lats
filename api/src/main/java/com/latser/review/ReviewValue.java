package com.latser.review;

import com.latser.common.Nullable;
import com.fasterxml.jackson.annotation.JsonSubTypes;
import com.fasterxml.jackson.annotation.JsonTypeInfo;
import com.latser.analysis.DrawingUnit;
import com.latser.analysis.ElementKind;
import com.latser.analysis.LengthKind;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import io.swagger.v3.oas.annotations.media.DiscriminatorMapping;
import io.swagger.v3.oas.annotations.media.Schema;

/** 검토 항목의 값. valueType으로 구분한다. 판독하지 못한 값은 null이다. */
@JsonTypeInfo(use = JsonTypeInfo.Id.NAME, property = "valueType")
@JsonSubTypes({
        @JsonSubTypes.Type(value = ReviewValue.SegmentLength.class, name = "SEGMENT_LENGTH"),
        @JsonSubTypes.Type(value = ReviewValue.SegmentHeight.class, name = "SEGMENT_HEIGHT"),
        @JsonSubTypes.Type(value = ReviewValue.SegmentDiameter.class, name = "SEGMENT_DIAMETER"),
        @JsonSubTypes.Type(value = ReviewValue.Equipment.class, name = "EQUIPMENT"),
        @JsonSubTypes.Type(value = ReviewValue.DrawingUnitValue.class, name = "DRAWING_UNIT"),
        @JsonSubTypes.Type(value = ReviewValue.Legend.class, name = "LEGEND"),
        @JsonSubTypes.Type(value = ReviewValue.Comparison.class, name = "COMPARISON")})
@Schema(description = "검토 항목의 값. valueType으로 구분한다",
        oneOf = {ReviewValue.SegmentLength.class, ReviewValue.SegmentHeight.class, ReviewValue.SegmentDiameter.class,
                ReviewValue.Equipment.class, ReviewValue.DrawingUnitValue.class, ReviewValue.Legend.class,
                ReviewValue.Comparison.class},
        discriminatorProperty = "valueType",
        discriminatorMapping = {
                @DiscriminatorMapping(value = "SEGMENT_LENGTH", schema = ReviewValue.SegmentLength.class),
                @DiscriminatorMapping(value = "SEGMENT_HEIGHT", schema = ReviewValue.SegmentHeight.class),
                @DiscriminatorMapping(value = "SEGMENT_DIAMETER", schema = ReviewValue.SegmentDiameter.class),
                @DiscriminatorMapping(value = "EQUIPMENT", schema = ReviewValue.Equipment.class),
                @DiscriminatorMapping(value = "DRAWING_UNIT", schema = ReviewValue.DrawingUnitValue.class),
                @DiscriminatorMapping(value = "LEGEND", schema = ReviewValue.Legend.class),
                @DiscriminatorMapping(value = "COMPARISON", schema = ReviewValue.Comparison.class)})
public sealed interface ReviewValue {

    @Schema(name = "SegmentLengthValue", description = "구간 길이와 엘보 개수 (SHD 필수)")
    record SegmentLength(
            @NotNull LengthKind lengthKind,
            @Schema(example = "4.87") @Nullable Double lengthM,
            @Schema(example = "2") @Nullable Integer elbowCount) implements ReviewValue {
    }

    @Schema(name = "SegmentHeightValue", description = "구간 고저차 (SHD 필수)")
    record SegmentHeight(@Schema(description = "실외기 쪽 끝에서 실내기 쪽 끝으로 갈 때의 높이 변화(m). 내려가면 음수이고 올라가면 양수다",
            example = "-3.6") @Nullable Double heightDiffM) implements ReviewValue {
    }

    @Schema(name = "SegmentDiameterValue", description = "구간 관경. REUSE_PIPE일 때만 SHD 필수")
    record SegmentDiameter(
            @Schema(description = "액관(mm)", example = "9.52") @Nullable Double liquidMm,
            @Schema(description = "가스관(mm)", example = "15.88") @Nullable Double gasMm,
            @Schema(description = "기호표 기호(액관/가스관)", example = "B/D") @Nullable String legendSymbol)
            implements ReviewValue {
    }

    @Schema(name = "EquipmentValue", description = "장비 (SHD 필수)")
    record Equipment(
            @NotNull ElementKind elementKind,
            @Schema(example = "OAC-5-1") @Nullable String tag,
            @Schema(example = "ARUM140LTE5") @Nullable String model,
            @Schema(example = "40.0") @Nullable Double capacityKw) implements ReviewValue {
    }

    @Schema(name = "DrawingUnitValue", description = "도면 단위와 축척 (SHD 필수)")
    record DrawingUnitValue(
            @Nullable DrawingUnit unit,
            @Schema(example = "100") @Nullable Double scale) implements ReviewValue {
    }

    @Schema(name = "LegendValue", description = "기호표 한 행")
    record Legend(
            @Schema(example = "B") @NotBlank String symbol,
            @Schema(example = "9.52") @Nullable Double liquidMm,
            @Schema(example = "15.88") @Nullable Double gasMm,
            @Schema(example = "AXJ-YA1509N") @Nullable String model,
            @Schema(example = "냉매 관경") @Nullable String description) implements ReviewValue {
    }

    @Schema(name = "ComparisonValue", description = "도면 값과 문서 값의 대조")
    record Comparison(
            @Schema(example = "11") @Nullable String drawingValue,
            @Schema(example = "10") @Nullable String documentValue,
            @Schema(example = "대") @Nullable String unit,
            @Schema(example = "1") @Nullable String difference,
            @Schema(example = "INDOOR_UNIT") @Nullable String kind,
            @Schema(example = "AM072BN4DBH1") @Nullable String model,
            @Schema(example = "6.0") @Nullable Double capacityKw,
            @Schema(example = "내역서의 장비 모델을 확인할 수 없음") @Nullable String reason) implements ReviewValue {
    }
}
