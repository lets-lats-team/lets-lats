package com.latser.review;

import com.latser.common.Nullable;
import com.latser.common.Examples;
import com.latser.common.UserRef;
import io.swagger.v3.oas.annotations.media.Schema;

import java.time.Instant;
import java.util.List;
import java.util.UUID;

@Schema(description = "검토 항목. original은 원본 판독값, adopted는 채택한 값이다. elementId로 미리보기 요소와 N:1로 연결한다")
public record ReviewItem(
        @Schema(example = Examples.REVIEW_ITEM_ID) UUID itemId,
        @Schema(example = Examples.SYSTEM_KEY) @Nullable String systemKey,
        @Schema(example = "OAC-5-1:seg-12:length") String targetKey,
        @Schema(example = "seg-12") @Nullable String elementId,
        ReviewItemKind kind,
        ReviewStatus status,
        @Nullable Verdict verdict,
        ReviewValue original,
        @Nullable ReviewValue adopted,
        @Schema(description = "보류 코드. 알려진 값: AI_NO_RESPONSE, AI_UNREADABLE, AI_DISAGREE, AI_NO_EVIDENCE, AI_NOT_ATTACHED, "
                + "AI_OUT_OF_DOMAIN, AI_CONFLICT, AI_BUDGET, AI_DISABLED, USER_HELD, NEEDS_FLOOR_HEIGHT, NEEDS_UNIT, CAD_UNREADABLE, CAD_NO_RISER_FLOORS, "
                + "CAD_CONFLICT, CAD_DISCONNECTED, CAD_NO_OUTDOOR, CAD_MULTIPLE_OUTDOOR, CAD_UNKNOWN_UNIT_KIND, CAD_NOT_BINARY, "
                + "CAD_CYCLE, CAD_TOO_DEEP. 새 값이 더해질 수 있다",
                example = "USER_HELD") @Nullable String holdCode,
        @Schema(description = "마지막 HOLD 이력의 사유", example = "입상 위치 현장 확인 필요") @Nullable String holdReason,
        @Schema(description = "SHD에 꼭 들어가야 하는 값", example = "true") boolean shdRequired,
        List<SourceRef> sourceRefs,
        @Nullable Revision lastRevision,
        @Schema(description = "장비일람표에 적힌 형식. 장비 항목에만 있다", example = "4방향 천장카세트형") @Nullable String typeText,
        @Nullable EquipmentRequirements requirements,
        @Schema(description = "LG 모델 후보. 장비 항목에만 있고 후보가 없으면 빈 목록이다. 고르는 것은 담당자다")
        @Nullable List<ModelCandidate> modelCandidates) {

    ReviewItem withSourceRefs(List<SourceRef> refs) {
        return new ReviewItem(itemId, systemKey, targetKey, elementId, kind, status, verdict, original, adopted, holdCode,
                holdReason, shdRequired, refs, lastRevision, typeText, requirements, modelCandidates);
    }

    @Schema(description = "장비일람표의 요구 규격과 첨부 문서의 지정 근거")
    public record EquipmentRequirements(
            @Schema(example = "37.5") @Nullable Double heatingKw,
            @Schema(example = "3/4/380/60") @Nullable String powerSupply,
            @Schema(example = "R410A") @Nullable String refrigerant,
            @Schema(description = "도면 원문과 별도로 확인한 문서 지정 모델", example = "RNW072QT2S") @Nullable String documentModel,
            @Schema(example = "false") @Nullable Boolean modelConflict,
            @Schema(description = "문서 출처와 장비 조건 및 확인 사유", example = "[\"내역서 3쪽 / 에너지 효율 1등급 충족 여부 확인 필요\"]")
            @Nullable List<String> documentNotes,
            @Schema(example = "false") boolean ambiguous) {
    }

    @Schema(name = "ModelCandidate", description = "도면 장비에 맞는 LG 모델 후보")
    public record ModelCandidate(
            @Schema(example = "RNW072PA2S") String model,
            @Schema(example = "인공지능 3.0 듀얼베인 카세트 - 일반") @Nullable String name,
            @Schema(description = "냉방 용량(kW)", example = "7.2") @Nullable Double coolingKw,
            @Schema(description = "후보로 고른 까닭. 알려진 값: EXACT_MODEL, SAME_CAPACITY, NEXT_LARGER, TYPE_UNKNOWN. 새 값이 더해질 수 있다",
                    example = "SAME_CAPACITY") String reason,
            @Schema(description = "AI가 고른 형식. AI를 쓰지 않은 후보는 null", example = "천장형 카세트 4Way") @Nullable String aiType,
            @Schema(description = "두 AI의 답이 같은지. AI를 쓰지 않은 후보는 null", example = "true") @Nullable Boolean aiAgreed) {
    }

    @Schema(description = "마지막 수정 이력")
    public record Revision(
            @Schema(example = "3") int revisionNo,
            UserRef changedBy,
            @Schema(example = "현장 실측값으로 수정") String reason,
            @Schema(example = Examples.TIME) Instant changedAt) {
    }
}
