package com.latser.analysis;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.Size;

import java.util.List;

@Schema(description = "A04A 2D 미리보기의 건축 배경 겹. 단순화한 선이다")
public record PreviewBackground(
        Preview.Bounds bounds,
        List<Polyline> polylines,
        @Schema(description = "방 이름 글자와 위치(mm). 없으면 빈 목록") List<Room> rooms,
        @Schema(description = "단순화 허용 오차(mm)", example = "50.0") double simplifiedToleranceMm) {

    public record Polyline(
            @Schema(description = "[x, y] 점 목록(mm)", example = "[[0.0, 0.0], [61400.0, 0.0], [61400.0, 42000.0]]")
            @Size(min = 2) List<@Size(min = 2, max = 2) List<Double>> points) {
    }

    public record Room(
            @Schema(description = "방 이름", example = "회의실") String text,
            @Schema(description = "글자 위치 x(mm)", example = "12500.0") double x,
            @Schema(description = "글자 위치 y(mm)", example = "8300.0") double y) {
    }
}
