package com.latser.analysis;

import tools.jackson.databind.JsonNode;

import java.math.BigDecimal;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.Set;

/** 워커가 저장한 계통(graph_json) 목록을 배관 잇기 화면 응답(TopologyView)으로 바꾼다. 좌표는 반올림 손실 없이 mm로 낸다 */
final class TopologyBuilder {

    private static final Set<String> UNIT_KINDS = Set.of("INDOOR", "OUTDOOR", "UNIT");

    private TopologyBuilder() {
    }

    static TopologyView build(List<GraphEntry> entries, int unmatchedLinkHints, int unmatchedUnitHints) {
        List<TopologyView.Fragment> fragments = new ArrayList<>();
        double minX = Double.POSITIVE_INFINITY;
        double minY = Double.POSITIVE_INFINITY;
        double maxX = Double.NEGATIVE_INFINITY;
        double maxY = Double.NEGATIVE_INFINITY;

        List<GraphEntry> ordered = entries.stream()
                .sorted(Comparator.comparing(GraphEntry::systemKey, NaturalOrder.INSTANCE))
                .toList();

        for (GraphEntry entry : ordered) {
            JsonNode graph = entry.graph();
            double mmPerUnit = graph.path("mmPerUnit").asDouble(1.0);
            if (!Double.isFinite(mmPerUnit) || mmPerUnit <= 0) {
                mmPerUnit = 1.0;
            }
            String holdReason = graph.path("holdReason").isString() ? graph.path("holdReason").asString() : null;

            List<TopologyView.Pipe> pipes = new ArrayList<>();
            for (JsonNode p : graph.path("pipes")) {
                List<List<Double>> pts = new ArrayList<>();
                for (JsonNode pt : p.path("points")) {
                    if (pt.size() < 2) {
                        continue;
                    }
                    double x = mm(pt.path(0).asDouble(), mmPerUnit);
                    double y = mm(pt.path(1).asDouble(), mmPerUnit);
                    if (!Double.isFinite(x) || !Double.isFinite(y)) {
                        continue;
                    }
                    pts.add(List.of(x, y));
                }
                if (pts.size() >= 2) {
                    pipes.add(new TopologyView.Pipe(pts));
                    for (List<Double> pt : pts) {
                        minX = Math.min(minX, pt.get(0));
                        minY = Math.min(minY, pt.get(1));
                        maxX = Math.max(maxX, pt.get(0));
                        maxY = Math.max(maxY, pt.get(1));
                    }
                }
            }

            List<TopologyView.Terminal> terminals = new ArrayList<>();
            for (JsonNode t : graph.path("terminals")) {
                String kind = t.path("kind").asString("");
                double x = mm(t.path("x").asDouble(), mmPerUnit);
                double y = mm(t.path("y").asDouble(), mmPerUnit);
                if (kind.isEmpty() || !Double.isFinite(x) || !Double.isFinite(y)) {
                    continue;
                }
                terminals.add(new TopologyView.Terminal(x, y, kind));
                minX = Math.min(minX, x);
                minY = Math.min(minY, y);
                maxX = Math.max(maxX, x);
                maxY = Math.max(maxY, y);
            }

            // 원본 좌표 정밀도가 유지되는 candidates에서만 추출한다. candidates가 없는 옛 분석은 nodes로 폴백하지 않는다
            List<TopologyView.Unit> units = new ArrayList<>();
            for (JsonNode c : graph.path("candidates")) {
                String kind = c.path("kind").asString("");
                double x = mm(c.path("x").asDouble(), mmPerUnit);
                double y = mm(c.path("y").asDouble(), mmPerUnit);
                if (!UNIT_KINDS.contains(kind) || !Double.isFinite(x) || !Double.isFinite(y)) {
                    continue;
                }
                units.add(new TopologyView.Unit(x, y, kind));
                minX = Math.min(minX, x);
                minY = Math.min(minY, y);
                maxX = Math.max(maxX, x);
                maxY = Math.max(maxY, y);
            }

            int indoorCount = (int) units.stream().filter(u -> "INDOOR".equals(u.kind())).count();
            List<TopologyHints.LinkHint> suggestions = new ArrayList<>();
            // 후보 좌표는 워커에서 수동 지정과 같은 mm 단위로 저장한다.
            for (JsonNode row : graph.path("suggestions")) {
                List<Double> from = point(row.path("from"));
                List<Double> to = point(row.path("to"));
                String key = row.path("candidate").asString("");
                if (!from.isEmpty() && !to.isEmpty() && key.matches("(CONTACT|GAP)-[0-9a-f]{16}")) {
                    suggestions.add(new TopologyHints.LinkHint(from, to, 0, key));
                }
            }
            fragments.add(new TopologyView.Fragment(entry.systemKey(), holdReason, indoorCount, pipes, terminals, units,
                    suggestions, automaticLinks(graph.path("automaticLinks")), automaticLinks(graph.path("excludedAutomaticLinks")),
                    strings(graph.path("systemNames")), strings(graph.path("connectionReasons"))));
        }

        Preview.Bounds bounds = Double.isFinite(minX)
                ? new Preview.Bounds(minX, minY, maxX, maxY)
                : new Preview.Bounds(0.0, 0.0, 0.0, 0.0);
        return new TopologyView(bounds, unmatchedLinkHints, unmatchedUnitHints, fragments);
    }

    private static List<TopologyView.AutomaticLink> automaticLinks(JsonNode rows) {
        List<TopologyView.AutomaticLink> automaticLinks = new ArrayList<>();
        for (JsonNode row : rows) {
            List<Double> from = point(row.path("from"));
            List<Double> to = point(row.path("to"));
            String id = row.path("id").asString("");
            String reason = row.path("reason").asString("");
            if (!from.isEmpty() && !to.isEmpty() && id.matches("AUTO-[0-9a-f]{16}") && !reason.isEmpty()
                    && row.path("floors").isIntegralNumber()) {
                automaticLinks.add(new TopologyView.AutomaticLink(id, from, to, row.path("floors").asInt(),
                        reason, strings(row.path("handles"))));
            }
        }
        return automaticLinks;
    }

    /** 1.00001 * 1000 같은 IEEE 754 곱셈 꼬리 잡음을 없애면서 원본 정밀도를 그대로 유지한다 */
    private static double mm(double value, double mmPerUnit) {
        if (!Double.isFinite(value) || !Double.isFinite(mmPerUnit)) {
            return Double.NaN;
        }
        return BigDecimal.valueOf(value).multiply(BigDecimal.valueOf(mmPerUnit)).doubleValue();
    }

    private static List<Double> point(JsonNode p) {
        if (!p.isArray() || p.size() != 2 || !p.path(0).isNumber() || !p.path(1).isNumber()) {
            return List.of();
        }
        double x = p.path(0).asDouble();
        double y = p.path(1).asDouble();
        return Double.isFinite(x) && Double.isFinite(y) ? List.of(x, y) : List.of();
    }

    private static List<String> strings(JsonNode values) {
        List<String> result = new ArrayList<>();
        for (JsonNode value : values) {
            if (value.isString()) {
                result.add(value.asString());
            }
        }
        return result;
    }

    record GraphEntry(String systemKey, JsonNode graph) {
    }
}
