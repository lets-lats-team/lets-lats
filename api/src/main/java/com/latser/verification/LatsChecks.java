package com.latser.verification;

import com.latser.common.Nullable;
import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.NotNull;

import java.util.Map;

@Schema(description = "LATS 실물 검증 단계별 결과. shdImport SHD 파일 가져오기, valueMatch 값 대조, hvcReopen HVC 재열기, "
        + "systemCheck System Check. 그 밖의 단계는 extra(이름 → 결과)에 넣는다")
public record LatsChecks(
        @Nullable CheckStep shdImport,
        @Nullable CheckStep valueMatch,
        @Nullable CheckStep hvcReopen,
        @Nullable CheckStep systemCheck,
        @Schema(description = "추가 단계. 없으면 빈 객체") Map<String, CheckStep> extra) {

    /** 저장된 기록에 extra가 없어도 응답에는 빈 객체를 보낸다. */
    public LatsChecks {
        extra = extra == null ? Map.of() : extra;
    }

    public record CheckStep(
            @NotNull CheckStepResult result,
            @Schema(example = "경고 0건") @Nullable String note) {
    }
}
