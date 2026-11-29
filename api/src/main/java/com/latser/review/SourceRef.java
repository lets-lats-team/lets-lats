package com.latser.review;

import com.latser.common.Nullable;
import com.fasterxml.jackson.annotation.JsonSubTypes;
import com.fasterxml.jackson.annotation.JsonTypeInfo;
import com.latser.common.Examples;
import io.swagger.v3.oas.annotations.media.DiscriminatorMapping;
import io.swagger.v3.oas.annotations.media.Schema;

import java.time.Instant;
import java.util.UUID;

/** 근거 위치. kind로 구분한다(CAD, PDF, XLSX, HWP, AI, MANUAL). */
@JsonTypeInfo(use = JsonTypeInfo.Id.NAME, property = "kind")
@JsonSubTypes({
        @JsonSubTypes.Type(value = SourceRef.Cad.class, name = "CAD"),
        @JsonSubTypes.Type(value = SourceRef.Pdf.class, name = "PDF"),
        @JsonSubTypes.Type(value = SourceRef.Xlsx.class, name = "XLSX"),
        @JsonSubTypes.Type(value = SourceRef.Hwp.class, name = "HWP"),
        @JsonSubTypes.Type(value = SourceRef.Ai.class, name = "AI"),
        @JsonSubTypes.Type(value = SourceRef.Manual.class, name = "MANUAL")})
@Schema(description = "근거 위치. kind로 구분한다",
        oneOf = {SourceRef.Cad.class, SourceRef.Pdf.class, SourceRef.Xlsx.class, SourceRef.Hwp.class,
                SourceRef.Ai.class, SourceRef.Manual.class},
        discriminatorProperty = "kind",
        discriminatorMapping = {
                @DiscriminatorMapping(value = "CAD", schema = SourceRef.Cad.class),
                @DiscriminatorMapping(value = "PDF", schema = SourceRef.Pdf.class),
                @DiscriminatorMapping(value = "XLSX", schema = SourceRef.Xlsx.class),
                @DiscriminatorMapping(value = "HWP", schema = SourceRef.Hwp.class),
                @DiscriminatorMapping(value = "AI", schema = SourceRef.Ai.class),
                @DiscriminatorMapping(value = "MANUAL", schema = SourceRef.Manual.class)})
public sealed interface SourceRef {

    @Schema(name = "CadSourceRef", description = "도면 객체. x, y는 원본 도면 단위(unit)다")
    record Cad(
            @Schema(example = Examples.SOURCE_REF_ID) UUID sourceRefId,
            @Schema(example = Examples.DOCUMENT_ID) UUID documentId,
            @Schema(description = "객체 핸들", example = "6FFD") String handle,
            @Schema(example = "DVM_PIPE") String layer,
            @Schema(example = "1200.0") double x,
            @Schema(example = "3400.0") double y,
            @Schema(description = "원본 도면 단위", example = "mm") String unit) implements SourceRef {
    }

    @Schema(name = "PdfSourceRef", description = "PDF 페이지와 조항")
    record Pdf(
            @Schema(example = Examples.SOURCE_REF_ID) UUID sourceRefId,
            @Schema(example = Examples.DOCUMENT_ID_2) UUID documentId,
            @Schema(example = "12") int page,
            @Schema(example = "3.2.1") @Nullable String clauseNo,
            @Schema(description = "영역", example = "표 4") @Nullable String area) implements SourceRef {
    }

    @Schema(name = "XlsxSourceRef", description = "엑셀 시트와 셀")
    record Xlsx(
            @Schema(example = Examples.SOURCE_REF_ID) UUID sourceRefId,
            @Schema(example = Examples.DOCUMENT_ID_2) UUID documentId,
            @Schema(example = "공내역서") String sheet,
            @Schema(example = "F27") String cell) implements SourceRef {
    }

    @Schema(name = "HwpSourceRef", description = "HWP 조항과 절")
    record Hwp(
            @Schema(example = Examples.SOURCE_REF_ID) UUID sourceRefId,
            @Schema(example = Examples.DOCUMENT_ID_2) UUID documentId,
            @Schema(example = "제5조") @Nullable String clauseNo,
            @Schema(example = "냉매배관") @Nullable String section) implements SourceRef {
    }

    @Schema(name = "AiSourceRef", description = "Vision AI 판독 근거(시연 뒤)")
    record Ai(
            @Schema(example = Examples.SOURCE_REF_ID) UUID sourceRefId,
            @Schema(example = Examples.DOCUMENT_ID) UUID documentId,
            @Schema(description = "AI 역할", example = "V1") String role,
            @Schema(description = "잘라낸 이미지 키", example = "analyses/3f0c2a4e/ai/V1/seg-12.png") String imageKey,
            @Schema(example = "1") @Nullable Integer page,
            @Schema(example = "1200.0") @Nullable Double x,
            @Schema(example = "3400.0") @Nullable Double y) implements SourceRef {
    }

    @Schema(name = "ManualSourceRef", description = "담당자 입력 근거(현장 실측, 층고 입력). 문서가 없어 documentId는 늘 null이다")
    record Manual(
            @Schema(example = Examples.SOURCE_REF_ID) UUID sourceRefId,
            @Nullable UUID documentId,
            @Schema(example = "현장 실측 4.9 m") String note,
            @Schema(example = Examples.TIME) @Nullable Instant measuredAt) implements SourceRef {

        public Manual {
            if (documentId != null) {
                throw new IllegalArgumentException("MANUAL 근거에는 documentId가 없습니다.");
            }
        }
    }
}
