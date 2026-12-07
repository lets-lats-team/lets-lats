package com.latser.review;

import com.latser.common.InvalidRequestException;

/** A05로 들어온 값이 원본과 같은 종류이고 쓸 수 있는 범위인지 본다 */
final class ReviewValues {

    private ReviewValues() {
    }

    /** @param required 확정하는 SHD 필수 값이라 비어 있으면 안 되는지 */
    static void check(ReviewValue value, ReviewValue original, boolean required, String field) {
        require(value.getClass() == original.getClass(), field, "valueType이 원래 값과 다릅니다.");
        switch (value) {
            case ReviewValue.SegmentLength v -> {
                require(!required || v.lengthM() != null && v.elbowCount() != null, field, "길이와 엘보 개수를 입력해야 확정할 수 있습니다.");
                require(positive(v.lengthM()), field, "길이는 0보다 커야 합니다.");
                require(v.elbowCount() == null || v.elbowCount() >= 0, field, "엘보 개수는 0 이상이어야 합니다.");
            }
            case ReviewValue.SegmentHeight v -> {
                require(!required || v.heightDiffM() != null, field, "고저차를 입력해야 확정할 수 있습니다.");
                require(v.heightDiffM() == null || Double.isFinite(v.heightDiffM()), field, "고저차는 숫자여야 합니다.");
            }
            case ReviewValue.SegmentDiameter v -> {
                require(!required || v.liquidMm() != null && v.gasMm() != null, field, "액관과 가스관 관경을 입력해야 확정할 수 있습니다.");
                require(positive(v.liquidMm()) && positive(v.gasMm()), field, "관경은 0보다 커야 합니다.");
            }
            case ReviewValue.Equipment v -> {
                require(v.elementKind() == ((ReviewValue.Equipment) original).elementKind(), field, "장비 종류는 바꿀 수 없습니다.");
                require(!required || v.model() != null && !v.model().isBlank(), field, "모델을 골라야 확정할 수 있습니다.");
                require(positive(v.capacityKw()), field, "용량은 0보다 커야 합니다.");
            }
            case ReviewValue.DrawingUnitValue v -> {
                require(!required || v.unit() != null, field, "단위를 골라야 확정할 수 있습니다.");
                require(v.scale() == null || Double.isFinite(v.scale()) && v.scale() > 0, field, "축척은 0보다 커야 합니다.");
            }
            case ReviewValue.Legend v -> require(positive(v.liquidMm()) && positive(v.gasMm()), field, "관경은 0보다 커야 합니다.");
            case ReviewValue.Comparison v -> {
            }
        }
    }

    /** SHD에는 소수 둘째 자리까지 들어간다. 반올림해서 0이 되는 값도 받지 않는다 */
    private static boolean positive(Double v) {
        return v == null || Double.isFinite(v) && v >= 0.005;
    }

    private static void require(boolean ok, String field, String message) {
        if (!ok) {
            throw new InvalidRequestException(field + ".value", message);
        }
    }
}
