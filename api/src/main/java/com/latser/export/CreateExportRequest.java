package com.latser.export;

import com.fasterxml.jackson.annotation.JsonInclude;
import com.fasterxml.jackson.annotation.JsonSubTypes;
import com.latser.common.Nullable;
import com.fasterxml.jackson.annotation.JsonTypeInfo;
import com.latser.common.Examples;
import io.swagger.v3.oas.annotations.media.DiscriminatorMapping;
import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;

import java.util.UUID;

/** A06 출력 요청. format으로 나눠 SHD에만 targetVersion을 필수로 둔다. */
@JsonTypeInfo(use = JsonTypeInfo.Id.NAME, property = "format")
@JsonSubTypes({
        @JsonSubTypes.Type(value = CreateExportRequest.Shd.class, name = "SHD"),
        @JsonSubTypes.Type(value = CreateExportRequest.Csv.class, name = "CSV"),
        @JsonSubTypes.Type(value = CreateExportRequest.Pdf.class, name = "PDF")})
@Schema(description = "A06 출력 요청. format으로 구분한다. SHD는 그 계통의 SHD 필수 항목이 모두 CONFIRMED여야 하고 아니면 422 "
        + "SHD_REQUIRED_UNCONFIRMED. 초안 모델이 있으면 동의 전 422 SHD_DRAFT_CONFIRMATION_REQUIRED. 출력 불가 장비가 있으면 422 SHD_MODEL_UNSUPPORTED. 같은 requestId에 같은 입력이면 기존 출력을 돌려준다",
        oneOf = {CreateExportRequest.Shd.class, CreateExportRequest.Csv.class, CreateExportRequest.Pdf.class},
        discriminatorProperty = "format",
        discriminatorMapping = {
                @DiscriminatorMapping(value = "SHD", schema = CreateExportRequest.Shd.class),
                @DiscriminatorMapping(value = "CSV", schema = CreateExportRequest.Csv.class),
                @DiscriminatorMapping(value = "PDF", schema = CreateExportRequest.Pdf.class)})
public sealed interface CreateExportRequest {

    String systemKey();

    Integer reviewVersion();

    UUID requestId();

    @Schema(name = "ShdExportRequest", description = "LATS용 SHD 출력")
    record Shd(
            @Schema(example = Examples.SYSTEM_KEY) @NotBlank String systemKey,
            @Schema(description = "출력할 검토 버전. 현재 값과 다르면 409 REVIEW_VERSION_CONFLICT", example = "4") @NotNull @Min(0)
            Integer reviewVersion,
            @Schema(description = "대상 LATS 버전", example = "1.9.14.0") @NotBlank String targetVersion,
            @Schema(example = Examples.REQUEST_ID) @NotNull UUID requestId,
            @Schema(description = "전력과 전류 확인이 필요한 SHD 초안 출력에 동의", example = "true")
            @Nullable @JsonInclude(JsonInclude.Include.NON_NULL) Boolean draftAcknowledged) implements CreateExportRequest {
    }

    @Schema(name = "CsvExportRequest", description = "검토표 CSV 출력(시연 뒤)")
    record Csv(
            @Schema(example = Examples.SYSTEM_KEY) @NotBlank String systemKey,
            @Schema(description = "출력할 검토 버전. 현재 값과 다르면 409 REVIEW_VERSION_CONFLICT", example = "4") @NotNull @Min(0)
            Integer reviewVersion,
            @Schema(example = Examples.REQUEST_ID) @NotNull UUID requestId) implements CreateExportRequest {
    }

    @Schema(name = "PdfExportRequest", description = "검토표 PDF 출력(시연 뒤)")
    record Pdf(
            @Schema(example = Examples.SYSTEM_KEY) @NotBlank String systemKey,
            @Schema(description = "출력할 검토 버전. 현재 값과 다르면 409 REVIEW_VERSION_CONFLICT", example = "4") @NotNull @Min(0)
            Integer reviewVersion,
            @Schema(example = Examples.REQUEST_ID) @NotNull UUID requestId) implements CreateExportRequest {
    }
}
