package com.latser.review;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.Valid;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotEmpty;
import jakarta.validation.constraints.NotNull;

import java.util.List;

@Schema(description = "A05 검토 저장. reviewVersion이 현재 값과 다르면 409 REVIEW_VERSION_CONFLICT")
public record SaveReviewsRequest(
        @Schema(example = "3") @NotNull @Min(0) Integer reviewVersion,
        @NotEmpty List<@NotNull @Valid ReviewChange> items) {
}
