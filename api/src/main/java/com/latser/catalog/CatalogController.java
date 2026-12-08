package com.latser.catalog;

import com.latser.common.ErrorResponses;
import io.swagger.v3.oas.annotations.Operation;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;

import static com.latser.common.ErrorCode.UNAUTHENTICATED;

@RestController
class CatalogController {

    private final Catalog catalog;

    CatalogController(Catalog catalog) {
        this.catalog = catalog;
    }

    @Operation(summary = "A17 LG 모델 목록", description = "장비 검토 항목에서 모델을 고를 때 쓴다. 검토 항목의 modelCandidates에 원하는 모델이 없을 때 보여 준다.")
    @GetMapping("/api/catalog/models")
    @ErrorResponses(UNAUTHENTICATED)
    List<CatalogModel> models() {
        return catalog.models();
    }
}
