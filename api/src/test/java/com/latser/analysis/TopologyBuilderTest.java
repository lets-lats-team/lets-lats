package com.latser.analysis;

import org.junit.jupiter.api.Test;
import tools.jackson.databind.json.JsonMapper;

import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;

/** TopologyBuilder 순수 단위 시험: mm 환산 정밀도, candidates 단일 출처, bounds 규칙, 자연 정렬 */
class TopologyBuilderTest {

    static final JsonMapper JSON = JsonMapper.builder().build();

    @Test
    void showsInvestigatedCrossFloorSuggestionWithoutBatchStrength() {
        var graph = JSON.readTree("""
                {"holdReason":"DISCONNECTED","suggestions":[
                  {"from":[1000,1000],"to":[3000,2000],"floors":-2,
                   "candidate":"AGENT-1234567890abcdef","strong":true,"reason":"조사 후 검산한 연결"}]}
                """);
        var topology = TopologyBuilder.build(List.of(new TopologyBuilder.GraphEntry("ODU-1", graph)), 0, 0, null);
        var proposal = topology.fragments().getFirst().suggestions().getFirst();
        assertThat(proposal.candidate()).isEqualTo("AGENT-1234567890abcdef");
        assertThat(proposal.floors()).isEqualTo(-2);
        assertThat(proposal.strong()).isFalse();
        var hint = JSON.readValue("""
                {"links":[{"from":[1000,1000],"to":[3000,2000],"floors":-2,"candidate":"AGENT-1234567890abcdef"}]}
                """, TopologyHintsInput.class);
        hint.requireFiniteCoordinates();
        assertThat(hint.normalizedOrNull().links().getFirst().candidate()).isEqualTo(proposal.candidate());
    }

    @Test
    void servesFloorGeometryAndExactRiserPointsInMillimeters() {
        var graph = JSON.readTree("""
                {"mmPerUnit":1000, "floorRegions":[
                  {"id":"floor-1","floor":"1층","label":"1층","purpose":"INSTALLATION",
                   "level":1,"outline":[[0,0],[3,0],[3,3],[0,0]],"indoorCount":1,"outdoorCount":0}],
                 "nodes":[{"targetKey":"odu","kind":"OUTDOOR","x":1,"y":1},
                          {"targetKey":"idu-1","kind":"INDOOR","x":3,"y":2}],
                 "segments":[{"targetKey":"seg-1","from":"odu","to":"idu-1","points":[[1,1],[3,2]],
                    "floorLines":[[[1,1],[1.2,1]],[[2.8,2],[3,2]]],
                    "floorPath":["1층","층 확인 필요"],"floorTransitions":[
                      {"from":{"point":[1.00001,1],"floorId":"floor-1","floor":"1층"},
                       "to":{"point":[3,2],"floorId":null,"floor":null},"through":[]}]}]}
                """);
        var topology = TopologyBuilder.build(List.of(new TopologyBuilder.GraphEntry("ODU-1", graph)), 0, 0, null);
        var preview = PreviewBuilder.build("ODU-1", graph, false);
        assertThat(topology.floorRegions()).isEqualTo(preview.floorRegions());
        assertThat(preview.floorRegions().getFirst().outline()).contains(List.of(3000.0, 3000.0));
        var transition = preview.elements().getFirst().floorTransitions().getFirst();
        assertThat(transition.from().point()).containsExactly(1000.01, 1000.0);
        assertThat(transition.from().floorId()).isEqualTo("floor-1");
        assertThat(transition.to().floor()).isNull();
        assertThat(preview.elements().stream().filter(e -> e.elementId().startsWith("seg-1-run-"))).hasSize(2);
        assertThat(PreviewBuilder.build("ODU-1", JSON.readTree("""
                {"pipes":[{"points":[[0,0],[1,1]]}]}
                """), false).floorRegions()).isEmpty();
    }

    @Test
    void preservesExactMmPrecisionAndCountsIndoorFromCandidatesOnly() {
        String meterGraph = """
                {
                  "mmPerUnit": 1000.0,
                  "holdReason": "DISCONNECTED",
                  "pipes": [
                    {"points": [[1.0, 2.0], [3.5, 2.0]]},
                    {"points": [[99.0, 99.0]]}
                  ],
                  "terminals": [
                    {"x": 1.0, "y": 2.0, "kind": "OUTDOOR"},
                    {"x": 3.5, "y": 2.0, "kind": "OPEN"}
                  ],
                  "candidates": [
                    {"x": 1.00001, "y": 2.0, "kind": "OUTDOOR"},
                    {"x": 1.00004, "y": 2.0, "kind": "OUTDOOR"},
                    {"x": 3.5, "y": 2.5, "kind": "INDOOR"},
                    {"x": 4.0, "y": 2.5, "kind": "UNIT"},
                    {"x": 2.0, "y": 2.0, "kind": "BRANCH"}
                  ]
                }""";
        String legacyWithoutCandidates = """
                {
                  "mmPerUnit": 1000.0,
                  "holdReason": "DISCONNECTED",
                  "pipes": [],
                  "terminals": [],
                  "nodes": [
                    {"targetKey": "odu", "kind": "OUTDOOR", "x": 1.0, "y": 2.0},
                    {"targetKey": "idu-1", "kind": "INDOOR", "x": 5.0, "y": 6.0}
                  ]
                }""";

        TopologyView view = TopologyBuilder.build(List.of(
                new TopologyBuilder.GraphEntry("PIPE-10", JSON.readTree(legacyWithoutCandidates)),
                new TopologyBuilder.GraphEntry("PIPE-2", JSON.readTree(meterGraph))
        ), 2, 1, null);

        assertThat(view.unmatchedLinkHints()).isEqualTo(2);
        assertThat(view.unmatchedUnitHints()).isEqualTo(1);
        assertThat(view.fragments()).extracting(TopologyView.Fragment::systemKey)
                .containsExactly("PIPE-2", "PIPE-10");

        TopologyView.Fragment pipe2 = view.fragments().get(0);
        assertThat(pipe2.holdReason()).isEqualTo("DISCONNECTED");
        assertThat(pipe2.pipes()).hasSize(1);
        assertThat(pipe2.pipes().get(0).points()).containsExactly(List.of(1000.0, 2000.0), List.of(3500.0, 2000.0));
        assertThat(pipe2.units()).extracting(TopologyView.Unit::x)
                .containsExactly(1000.01, 1000.04, 3500.0, 4000.0);
        assertThat(pipe2.indoorUnitCount()).isEqualTo(1);

        // candidates가 없는 옛 분석은 nodes로 폴백하지 않는다
        TopologyView.Fragment pipe10 = view.fragments().get(1);
        assertThat(pipe10.units()).isEmpty();
        assertThat(pipe10.indoorUnitCount()).isZero();

        // 1점짜리 무효 pipe(99, 99)는 bounds에 들어가지 않는다
        assertThat(view.bounds()).isEqualTo(new Preview.Bounds(1000.0, 2000.0, 4000.0, 2500.0));
    }

    @Test
    void boundsUsesActualSingleUnitOffOriginAndZeroesOnlyWhenAllEmpty() {
        String emptyFrag = """
                {"mmPerUnit": 1.0, "holdReason": "NO_OUTDOOR", "pipes": [], "terminals": [], "candidates": []}""";
        String offOriginUnit = """
                {"mmPerUnit": 1.0, "holdReason": "DISCONNECTED", "pipes": [], "terminals": [],
                 "candidates": [{"x": -518560.0, "y": 1186201.0, "kind": "OUTDOOR"}]}""";

        TopologyView mixed = TopologyBuilder.build(List.of(
                new TopologyBuilder.GraphEntry("PIPE-1", JSON.readTree(emptyFrag)),
                new TopologyBuilder.GraphEntry("ODU-1", JSON.readTree(offOriginUnit))
        ), 0, 0, null);
        assertThat(mixed.bounds()).isEqualTo(new Preview.Bounds(-518560.0, 1186201.0, -518560.0, 1186201.0));

        TopologyView allEmpty = TopologyBuilder.build(List.of(
                new TopologyBuilder.GraphEntry("PIPE-1", JSON.readTree(emptyFrag))
        ), 0, 0, null);
        assertThat(allEmpty.bounds()).isEqualTo(new Preview.Bounds(0.0, 0.0, 0.0, 0.0));

        TopologyView noFragments = TopologyBuilder.build(List.of(), 0, 0, null);
        assertThat(noFragments.bounds()).isEqualTo(new Preview.Bounds(0.0, 0.0, 0.0, 0.0));
        assertThat(noFragments.fragments()).isEmpty();
        assertThat(noFragments.pipeNotes()).isEmpty();
    }

    @Test
    void keepsOriginalPipeNoteCoordinatesAndUnattachedNotes() {
        var notes = JSON.readTree("""
                [{"id":"note-1","handle":"A1","text":"기존 냉매배관에 연결","point":[1000.01,2000],
                  "layer":"NOTE","kind":"EXISTING_CONNECTION","medium":"REFRIGERANT","status":"ATTACHED",
                  "terminal":[1200,2200],"systemKey":"PIPE-1","reason":"기존 배관 구간 길이 확인 필요","source":"CODE"},
                 {"id":"note-2","handle":"A2","text":"기존 제어선에 연결","point":[2000,3000],
                  "layer":"NOTE","kind":"UNRELATED","medium":"OTHER","status":"IGNORED","source":"CODE"}]
                """);
        TopologyView view = TopologyBuilder.build(List.of(), 0, 0, notes);
        assertThat(view.pipeNotes()).hasSize(2);
        assertThat(view.pipeNotes().getFirst().point()).containsExactly(1000.01, 2000.0);
        assertThat(view.pipeNotes().getFirst().terminal()).containsExactly(1200.0, 2200.0);
        assertThat(view.pipeNotes().getLast().terminal()).isNull();
    }
}
