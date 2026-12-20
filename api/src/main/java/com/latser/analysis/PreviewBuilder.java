package com.latser.analysis;

import tools.jackson.databind.JsonNode;

import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

/** 워커가 저장한 계통(graph_json)을 2D 미리보기로 바꾼다. 도면 좌표에 mmPerUnit을 곱해 mm로 낸다 */
final class PreviewBuilder {

    private static final Map<String, ElementKind> KINDS = Map.of("OUTDOOR", ElementKind.OUTDOOR_UNIT,
            "INDOOR", ElementKind.INDOOR_UNIT, "BRANCH", ElementKind.BRANCH_FITTING);

    private final double mmPerUnit;
    private final Map<String, String> tags = new HashMap<>();
    private final List<Preview.PreviewElement> elements = new ArrayList<>();

    private PreviewBuilder(double mmPerUnit) {
        this.mmPerUnit = mmPerUnit;
    }

    /** 그릴 것이 없는 계통(첫 분석의 고정 계통)은 null. hasBackground는 워커가 배경 파일을 올렸는지다 */
    static Preview build(String systemKey, JsonNode graph, boolean hasBackground) {
        PreviewBuilder b = new PreviewBuilder(graph.path("mmPerUnit").asDouble(1));
        b.tag(graph.path("outdoor"));
        b.tags(graph.path("root"));
        if (graph.path("segments").isEmpty()) {
            b.held(graph);
        } else {
            b.traced(graph);
        }
        if (b.elements.isEmpty()) {
            return null;
        }
        List<Double> x = b.elements.stream().flatMap(e -> e.points().stream()).map(List::getFirst).toList();
        List<Double> y = b.elements.stream().flatMap(e -> e.points().stream()).map(List::getLast).toList();
        return new Preview(systemKey, new Preview.Bounds(Collections.min(x), Collections.min(y), Collections.max(x),
                Collections.max(y)), b.elements, FloorRegion.read(graph, b.mmPerUnit), hasBackground);
    }

    /** 실외기부터 실내기까지 이은 계통 */
    private void traced(JsonNode graph) {
        Map<String, List<Double>> at = new HashMap<>();
        for (JsonNode n : graph.path("nodes")) {
            at.put(n.path("targetKey").asString(), point(n.path("x"), n.path("y")));
        }
        for (JsonNode s : graph.path("segments")) {
            String from = s.path("from").asString();
            String to = s.path("to").asString();
            List<List<Double>> line = line(s.path("points"));
            if (line.size() < 2) {          // 입상뿐인 구간과 선 좌표를 저장하기 전의 분석
                if (!at.containsKey(from) || !at.containsKey(to)) {
                    continue;
                }
                line = List.of(at.get(from), at.get(to));
            }
            String key = s.path("targetKey").asString();
            // 층 수를 모르는 기존 분석에는 추정 표시가 빠져 있고 riserFloors가 null이다
            boolean riserElbowsEstimated = s.path("riserFloors").isNull()
                    || s.path("estimated").valueStream().anyMatch(flag -> flag.asString().equals("riserElbows"));
            List<String> estimated = new ArrayList<>(s.path("estimated").valueStream().filter(JsonNode::isString).map(JsonNode::asString).toList());
            if (estimated.stream().noneMatch(flag -> flag.startsWith("installationHeight"))) {
                estimated.add("installationHeightUnverified");
            }
            elements.add(new Preview.PreviewElement(key, ElementKind.PIPE_SEGMENT, line, null, from, to,
                    riserElbowsEstimated ? true : null, estimated.isEmpty() ? null : estimated,
                    FloorRegion.integer(s, "riserFloors"),
                    s.path("floorPath").isArray() ? s.path("floorPath").valueStream().filter(JsonNode::isString).map(JsonNode::asString).toList() : null,
                    s.path("floorTransitions").isArray() ? transitions(s.path("floorTransitions")) : null));
            int run = 0;
            for (JsonNode points : s.path("floorLines")) {
                if (points.size() >= 2) {
                    elements.add(new Preview.PreviewElement(key + "-run-" + (++run), ElementKind.PIPE_SEGMENT,
                            line(points), null, null, null, null, null, null, null, null));
                }
            }
            // 모듈형 실외기에서 합류부까지의 배관은 구간의 선에 없다
            int i = 0;
            for (JsonNode feed : s.path("outdoorAssembly").path("feeds")) {
                i++;
                // 분할한 배관은 원본 핸들이 같아 개별 좌표가 없는 이전 분석만 핸들로 찾는다.
                JsonNode points = feed.path("points");
                if (!points.isArray()) {
                    for (JsonNode p : graph.path("pipes")) {
                        if (p.path("handle").equals(feed.path("handle"))) {
                            points = p.path("points");
                            break;
                        }
                    }
                }
                if (points.size() >= 2) {
                    elements.add(new Preview.PreviewElement(key + "-feed-" + i, ElementKind.PIPE_SEGMENT,
                            line(points), null, null, null, null, null, null, null, null));
                }
            }
        }
        for (JsonNode n : graph.path("nodes")) {
            unit(n.path("targetKey").asString(), n);
        }
    }

    /** 끊기거나 실외기를 못 찾아 보류한 계통. 구간이 없어 배관을 하나씩 그리고 실내기나 실외기로 확인한 장비만 낸다 */
    private void held(JsonNode graph) {
        for (JsonNode p : graph.path("pipes")) {
            List<List<Double>> line = line(p.path("points"));
            if (line.size() >= 2) {
                elements.add(new Preview.PreviewElement("pipe-" + (elements.size() + 1), ElementKind.PIPE_SEGMENT, line, null, null, null, null, null, null, null, null));
            }
        }
        JsonNode odu = null;
        for (JsonNode n : graph.path("nodes")) {
            if (n.path("targetKey").asString().equals("odu")) {
                odu = n;
                unit("odu", n);
            }
        }
        int i = 0;
        for (JsonNode c : graph.path("candidates")) {
            i++;
            if (odu == null || !c.path("handle").equals(odu.path("handle"))) {
                unit("candidate-" + i, c);
            }
        }
    }

    private void unit(String id, JsonNode node) {
        ElementKind kind = KINDS.get(node.path("kind").asString());
        if (kind != null) {
            elements.add(new Preview.PreviewElement(id, kind, List.of(point(node.path("x"), node.path("y"))), tags.get(id), null, null, null, null, null, null, null));
        }
    }

    private List<Preview.FloorTransition> transitions(JsonNode rows) {
        List<Preview.FloorTransition> result = new ArrayList<>();
        for (JsonNode row : rows) {
            Preview.FloorStep from = step(row.path("from"));
            Preview.FloorStep to = step(row.path("to"));
            if (from == null || to == null) continue;
            List<Preview.FloorStep> through = new ArrayList<>();
            for (JsonNode p : row.path("through")) {
                Preview.FloorStep middle = step(p);
                if (middle != null) through.add(middle);
            }
            result.add(new Preview.FloorTransition(from, to, through));
        }
        return result;
    }

    private Preview.FloorStep step(JsonNode row) {
        List<Double> point = FloorRegion.point(row.path("point"), mmPerUnit);
        return point.isEmpty() ? null : new Preview.FloorStep(point,
                row.path("floorId").asString(null), row.path("floor").asString(null));
    }

    private List<List<Double>> line(JsonNode points) {
        List<List<Double>> line = new ArrayList<>();
        for (JsonNode p : points) {
            line.add(point(p.path(0), p.path(1)));
        }
        return line;
    }

    private List<Double> point(JsonNode x, JsonNode y) {
        return List.of(mm(x), mm(y));
    }

    private double mm(JsonNode v) {
        return Math.round(v.asDouble() * mmPerUnit * 10) / 10.0;
    }

    private void tags(JsonNode node) {
        tag(node);
        for (JsonNode child : node.path("children")) {
            tags(child);
        }
    }

    private void tag(JsonNode node) {
        if (node.path("tag").isString()) {
            tags.put(node.path("targetKey").asString(), node.path("tag").asString());
        }
    }
}
