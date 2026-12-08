package com.latser.export;

import tools.jackson.databind.JsonNode;
import tools.jackson.databind.node.JsonNodeFactory;
import tools.jackson.databind.node.ObjectNode;

import java.util.Map;

/** 워커가 SHD를 만드는 입력(worker/export/shd_tree.py). 계통의 트리 모양에 담당자가 확정한 값을 넣는다 */
final class ShdSnapshot {

    private ShdSnapshot() {
    }

    /** @param confirmed 계통 키를 뗀 검토 항목 키(odu, seg-1:length)별 확정값. SHD 필수 항목은 모두 들어 있다 */
    static ObjectNode of(JsonNode graph, Map<String, JsonNode> confirmed) {
        ObjectNode snapshot = JsonNodeFactory.instance.objectNode();
        snapshot.set("system_name", graph.get("system_name"));
        snapshot.putObject("outdoor").set("model", confirmed.get("odu").get("model"));
        ObjectNode root = (ObjectNode) graph.get("root").deepCopy();
        fill(root, 0, confirmed);
        snapshot.set("root", root);
        return snapshot;
    }

    /** @param parentHeightM 실외기에서 부모까지의 높이. 검토 항목은 구간별 값이고 SHD는 실외기부터 더한 값이다 */
    private static void fill(ObjectNode node, double parentHeightM, Map<String, JsonNode> confirmed) {
        String segment = node.get("segmentKey").asString();
        JsonNode length = confirmed.get(segment + ":length");
        JsonNode diameter = confirmed.get(segment + ":diameter");
        boolean sized = diameter != null && diameter.path("liquidMm").isNumber() && diameter.path("gasMm").isNumber();
        ObjectNode pipe = (ObjectNode) node.get("pipe");
        pipe.set("real_m", length.get("lengthM"));
        pipe.set("elbows", length.get("elbowCount"));
        // 확정하지 않은 관경은 LATS가 정한다
        pipe.set("liquid_mm", sized ? diameter.get("liquidMm") : null);
        pipe.set("gas_mm", sized ? diameter.get("gasMm") : null);
        double heightM = Math.round((parentHeightM + confirmed.get(segment + ":height").get("heightDiffM").asDouble()) * 1000) / 1000.0;
        node.put("height_diff_m", heightM);
        if (node.get("type").asString().equals("INDOOR")) {
            node.set("model", confirmed.get(node.get("targetKey").asString()).get("model"));
        }
        node.path("children").forEach(child -> fill((ObjectNode) child, heightM, confirmed));
    }
}
