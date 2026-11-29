package com.latser.verification;

import com.latser.common.Nullable;
import com.latser.verification.LatsChecks.CheckStep;
import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.Valid;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;

import java.util.Map;

/** A08 요청용. 응답(LatsChecks)과 달리 extra를 생략할 수 있다. */
@Schema(description = "A08에 보내는 단계별 결과. 단계 이름은 LatsChecks와 같다. extra는 생략할 수 있다")
public record LatsChecksInput(
        @Nullable @Valid CheckStep shdImport,
        @Nullable @Valid CheckStep valueMatch,
        @Nullable @Valid CheckStep hvcReopen,
        @Nullable @Valid CheckStep systemCheck,
        @Nullable Map<@NotBlank String, @NotNull @Valid CheckStep> extra) {
}
