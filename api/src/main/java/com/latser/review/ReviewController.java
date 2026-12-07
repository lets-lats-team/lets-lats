package com.latser.review;

import com.latser.auth.LoginUser;
import com.latser.common.Access;
import com.latser.common.ErrorResponses;
import com.latser.common.Examples;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.Parameter;
import jakarta.validation.Valid;
import org.springframework.http.MediaType;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.web.bind.annotation.PatchMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RestController;

import java.util.UUID;

import static com.latser.common.ErrorCode.ANALYSIS_NOT_READY;
import static com.latser.common.ErrorCode.FORBIDDEN;
import static com.latser.common.ErrorCode.NOT_FOUND;
import static com.latser.common.ErrorCode.REVIEW_VERSION_CONFLICT;
import static com.latser.common.ErrorCode.UNAUTHENTICATED;
import static com.latser.common.ErrorCode.VALIDATION_FAILED;

@RestController
class ReviewController {

    private final ReviewRepository reviews;
    private final Access access;

    ReviewController(ReviewRepository reviews, Access access) {
        this.reviews = reviews;
        this.access = access;
    }

    @Operation(summary = "A05 검토 저장(수정, 확정, 보류)")
    @PatchMapping(value = "/api/analyses/{analysisId}/reviews", consumes = MediaType.APPLICATION_JSON_VALUE)
    @ErrorResponses({VALIDATION_FAILED, UNAUTHENTICATED, FORBIDDEN, NOT_FOUND, REVIEW_VERSION_CONFLICT, ANALYSIS_NOT_READY})
    ReviewSaved saveReviews(@Parameter(example = Examples.ANALYSIS_ID) @PathVariable UUID analysisId,
                            @Valid @RequestBody SaveReviewsRequest request,
                            @AuthenticationPrincipal LoginUser user) {
        access.requireAnalysisOwner(analysisId, user);
        return new ReviewSaved(reviews.save(analysisId, request, user.id()));
    }
}
