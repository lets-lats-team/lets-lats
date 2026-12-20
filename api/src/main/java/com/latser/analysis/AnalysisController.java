package com.latser.analysis;

import com.latser.auth.LoginUser;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import com.latser.common.Access;
import com.latser.common.ApiException;
import com.latser.common.ErrorResponses;
import com.latser.common.Examples;
import com.latser.common.InvalidRequestException;
import com.latser.common.NotFoundException;
import com.latser.common.ObjectStorage;
import com.latser.common.Scope;
import com.latser.common.Nullable;
import com.latser.common.Skeleton;
import com.latser.review.ReviewItem;
import com.latser.review.ReviewRepository;
import com.latser.review.ReviewStatus;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.Parameter;
import jakarta.validation.Valid;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import org.springframework.http.CacheControl;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;
import tools.jackson.core.type.TypeReference;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;
import tools.jackson.databind.node.JsonNodeFactory;
import tools.jackson.databind.node.ObjectNode;

import java.nio.ByteBuffer;
import java.nio.charset.CharacterCodingException;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Base64;
import java.util.Comparator;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.TreeMap;
import java.util.UUID;
import java.util.stream.Collectors;

import static com.latser.common.ErrorCode.ANALYSIS_NOT_READY;
import static com.latser.common.ErrorCode.BACKGROUND_NOT_FOUND;
import static com.latser.common.ErrorCode.FORBIDDEN;
import static com.latser.common.ErrorCode.IDEMPOTENCY_CONFLICT;
import static com.latser.common.ErrorCode.NOT_FOUND;
import static com.latser.common.ErrorCode.UNAUTHENTICATED;
import static com.latser.common.ErrorCode.VALIDATION_FAILED;

@RestController
class AnalysisController {

    /** 분석 시도 한도. 계약상 3으로 고정이다 */
    static final int MAX_ATTEMPTS = 3;

    /** 배경 파일 크기 한도. 60,000점이면 약 1.5 MB다 */
    static final long BACKGROUND_MAX_BYTES = 5L * 1024 * 1024;

    private final AnalysisRepository analyses;
    private final JsonMapper json;
    private final ObjectStorage storage;

    private final Access access;
    private final ReviewRepository reviews;

    AnalysisController(AnalysisRepository analyses, JsonMapper json, Access access, ReviewRepository reviews, ObjectStorage storage) {
        this.storage = storage;
        this.reviews = reviews;
        this.access = access;
        this.analyses = analyses;
        this.json = json;
    }

    @Operation(summary = "A03 분석 시작")
    @PostMapping(value = "/api/projects/{projectId}/analyses", consumes = MediaType.APPLICATION_JSON_VALUE)
    @ResponseStatus(HttpStatus.ACCEPTED)
    @ErrorResponses({VALIDATION_FAILED, UNAUTHENTICATED, FORBIDDEN, NOT_FOUND, IDEMPOTENCY_CONFLICT})
    AnalysisAccepted createAnalysis(@Parameter(example = Examples.PROJECT_ID) @PathVariable UUID projectId,
                                    @Valid @RequestBody CreateAnalysisRequest request,
                                    @AuthenticationPrincipal LoginUser user) {
        access.requireProjectOwner(projectId, user);
        if ((request.branchHeightM() == null) != (request.indoorHeightM() == null)) {
            throw new InvalidRequestException("branchHeightM", "분기관 높이와 실내기 높이를 함께 입력하세요.");
        }
        if (request.branchHeightM() != null && (!Double.isFinite(request.branchHeightM()) || !Double.isFinite(request.indoorHeightM()))) {
            throw new InvalidRequestException("branchHeightM", "설치 높이는 0 이상인 유한한 숫자로 입력하세요.");
        }
        if (request.floorHeights() != null) {
            var levels = new HashSet<Integer>();
            for (var row : request.floorHeights()) {
                if (!Double.isFinite(row.heightM()) || !levels.add(row.level())) {
                    throw new InvalidRequestException("floorHeights", "층 번호는 중복 없이 지정하고 층고는 유한한 양수로 입력하세요.");
                }
            }
        }
        var keys = request.comparisonSystemKeys();
        if (keys != null && (request.documentIds() == null || request.documentIds().isEmpty()
                || request.layerRoles() == null || request.layerRoles().isEmpty() || Set.copyOf(keys).size() != keys.size())) {
            throw new InvalidRequestException("comparisonSystemKeys", "문서와 레이어 역할을 지정하고 대조할 계통을 중복 없이 선택하세요.");
        }
        if (request.topologyHints() != null) {
            request.topologyHints().requireFiniteCoordinates();
            if (request.layerRoles() == null && request.topologyHints().hasAny()) {
                throw new InvalidRequestException("topologyHints", "레이어 역할을 정한 분석에서만 배관 잇기 지정을 보낼 수 있습니다.");
            }
        }
        String requestHash = requestHash(request);
        // 다시 보낸 요청은 도면과 문서 확인 없이 판정한다. 같은 내용이면 기존 분석이고 다르면 409다
        var existing = analyses.findByRequest(projectId, request.requestId());
        if (existing.isPresent()) {
            return replayed(existing.get(), requestHash);
        }
        List<UUID> documentIds = request.documentIds() == null ? List.of() : request.documentIds();
        // 저장 입력은 A04가 그대로 돌려주므로 계약의 필수 값을 기본값으로 채운다
        TopologyHints topologyHints = request.topologyHints() == null ? null : request.topologyHints().normalizedOrNull();
        AnalysisInput input = new AnalysisInput(request.drawingId(), documentIds,
                request.scope() == null ? new Scope(null, null) : request.scope(),
                request.unit(), request.scale(),
                request.pipingMode() == null ? PipingMode.NEW_ROUTE : request.pipingMode(),
                request.floorCount(), request.floorHeightM(), request.branchHeightM(), request.indoorHeightM(),
                request.floorHeights(),
                request.layerRoles(), topologyHints, keys);
        analyses.insertIfAbsent(projectId, request.drawingId(), documentIds, json.writeValueAsString(input),
                request.requestId(), requestHash);
        // 같은 requestId가 동시에 들어와 INSERT가 밀렸어도 해시를 다시 비교한다. 행이 없으면 그 사이 프로젝트가 지워졌다
        return replayed(analyses.findByRequest(projectId, request.requestId()).orElseThrow(NotFoundException::new), requestHash);
    }

    private static AnalysisAccepted replayed(AnalysisRepository.Requested existing, String requestHash) {
        if (!existing.requestHash().equals(requestHash)) {
            throw new ApiException(IDEMPOTENCY_CONFLICT);
        }
        return existing.accepted();
    }

    /**
     * 값이 없는 키(null, 빈 배열, 빈 객체)를 안쪽부터 빼고 객체 키를 정렬한 요청 JSON의 해시.
     * 선택 입력이 나중에 늘어도 같은 재전송이 409가 되지 않는다(개발 계획 5.8의 2번). 기본값은 채우지 않는다
     */
    private String requestHash(CreateAnalysisRequest request) {
        return Skeleton.sha256Hex(json.writeValueAsString(canonical(json.valueToTree(request))));
    }

    /** 값이 없으면 null. 배열은 순서와 원소를 그대로 둔다(이 요청의 배열은 ID와 층 이름 같은 글자뿐이다) */
    private static JsonNode canonical(JsonNode node) {
        if (node.isObject()) {
            ObjectNode sorted = JsonNodeFactory.instance.objectNode();
            new TreeMap<>(node.propertyStream().collect(Collectors.toMap(Map.Entry::getKey, Map.Entry::getValue)))
                    .forEach((name, value) -> {
                        JsonNode kept = canonical(value);
                        if (kept != null) {
                            sorted.set(name, kept);
                        }
                    });
            return sorted.isEmpty() ? null : sorted;
        }
        return node.isNull() || node.isArray() && node.isEmpty() ? null : node;
    }

    @Operation(summary = "A04 분석 상태와 결과",
            description = "systemKey가 있으면 그 계통의 모든 검토 항목과 계통에 속하지 않은 항목, 그 계통의 preview를 준다. "
                    + "없으면 systems, layers, 계통에 속하지 않은 항목만 주고 preview는 null이다.")
    @GetMapping("/api/analyses/{analysisId}")
    @ErrorResponses({VALIDATION_FAILED, UNAUTHENTICATED, FORBIDDEN, NOT_FOUND})
    AnalysisView getAnalysis(
            @Parameter(example = Examples.ANALYSIS_ID) @PathVariable UUID analysisId,
            @Parameter(description = "계통 키", example = Examples.SYSTEM_KEY) @RequestParam(required = false) String systemKey,
            @Parameter(description = "검토 상태로 거르기", example = "HELD") @RequestParam(required = false) ReviewStatus status,
            @Parameter(description = "이전 응답의 nextCursor", example = "eyJpdGVtIjoxMDB9") @RequestParam(required = false) String cursor,
            @Parameter(description = "검토 항목 한 쪽 개수(1~200)", example = "100")
            @RequestParam(defaultValue = "100") @Min(1) @Max(200) int limit,
            @AuthenticationPrincipal LoginUser user) {
        access.requireAnalysisOwner(analysisId, user);
        String after = cursor == null ? null : decodeCursor(cursor);
        // 검토 버전을 먼저 읽는다. 그 뒤에 A05가 끼어들면 옛 버전과 새 값이 나가고 다음 저장이 409라 덮어쓰지 않는다
        AnalysisRepository.Row row = analyses.find(analysisId).orElseThrow(NotFoundException::new);
        Preview preview = systemKey == null ? null : PreviewBuilder.build(systemKey,
                json.readTree(analyses.graph(analysisId, systemKey).orElseThrow(NotFoundException::new)), hasBackground(row));
        List<ReviewItem> items = reviews.items(analysisId, systemKey, status).stream()
                .filter(i -> after == null || NaturalOrder.INSTANCE.compare(i.targetKey(), after) > 0)
                .sorted(Comparator.comparing(ReviewItem::targetKey, NaturalOrder.INSTANCE))
                .toList();
        String next = items.size() > limit ? encodeCursor(items.get(limit - 1).targetKey()) : null;
        List<ReviewItem> page = items.subList(0, Math.min(limit, items.size()));
        SuggestedInputs suggested = row.suggestedInputsJson() == null ? null
                : json.readValue(row.suggestedInputsJson(), SuggestedInputs.class);
        boolean first = after == null;
        AnalysisInput input = json.readValue(row.inputJson(), AnalysisInput.class);
        return new AnalysisView(row.id(), row.projectId(), row.state(), row.stage(), row.errorCode(), row.attemptNo(),
                MAX_ATTEMPTS, row.reviewVersion(), row.compareVersion(), input,
                first ? layers(analysisId) : List.of(), suggested, first ? systems(analysisId, input.drawingId()) : List.of(), page, next,
                first ? preview : null);
    }

    private static String encodeCursor(String targetKey) {
        return Base64.getUrlEncoder().withoutPadding().encodeToString(targetKey.getBytes(StandardCharsets.UTF_8));
    }

    private static String decodeCursor(String cursor) {
        try {
            // new String은 깨진 UTF-8을 다른 글자로 바꿔 400 대신 빈 목록이 된다
            return StandardCharsets.UTF_8.newDecoder().decode(ByteBuffer.wrap(Base64.getUrlDecoder().decode(cursor))).toString();
        } catch (IllegalArgumentException | CharacterCodingException e) {
            throw new InvalidRequestException("cursor", "이전 응답의 nextCursor 값을 그대로 보내야 합니다.");
        }
    }

    private List<Layer> layers(UUID analysisId) {
        return analyses.layers(analysisId).stream()
                .map(l -> new Layer(l.name(), json.readValue(l.entityCounts(), COUNTS),
                        json.readValue(l.textSamples(), TEXTS), l.role() == null ? null : LayerRole.valueOf(l.role()),
                        aiCandidate(l.aiCandidates())))
                .toList();
    }

    private List<SystemSummary> systems(UUID analysisId, UUID drawingId) {
        var lengths = analyses.lengths(analysisId);
        return analyses.systems(analysisId).stream()
                .sorted(Comparator.comparing(AnalysisRepository.SystemRow::systemKey, NaturalOrder.INSTANCE))
                .map(s -> summarize(s, drawingId, lengths.getOrDefault(s.systemKey(), List.of())))
                .toList();
    }

    /**
     * 워커가 남긴 L1 후보. 역할과 근거가 12종 밖 코드나 다른 모양이면 응답을 깨지 않고 후보를 null로, 상태와 이유가 다른 모양이면 그 필드만 null로 둔다.
     * HELD 후보는 역할을 UNKNOWN으로 낸다. 모델이 낸 역할은 DB에만 남긴다(D-072, 역할 칸을 미리 채우는 화면이 검사에 걸린 역할을 채우지 않게).
     */
    private Layer.AiCandidate aiCandidate(String stored) {
        if (stored == null) {
            return null;
        }
        JsonNode candidate = json.readTree(stored);
        JsonNode role = candidate.path("role");
        JsonNode samples = candidate.path("evidenceSamples");
        if (!role.isString() || !samples.isArray()) {
            return null;
        }
        List<String> texts = new ArrayList<>();
        for (int i = 0; i < samples.size(); i++) {
            if (!samples.get(i).isString()) {
                return null;
            }
            texts.add(samples.get(i).asString());
        }
        AiCandidateStatus status = status(candidate.path("status"));
        boolean held = status == AiCandidateStatus.HELD;
        String holdCode = text(candidate.path("holdCode"));
        List<LayerRole> disagreed = held && "AI_DISAGREE".equals(holdCode)
                ? candidate.path("disagreedRoles").valueStream().flatMap(r -> layerRole(r).stream()).toList() : null;
        return layerRole(role)
                .map(r -> new Layer.AiCandidate(held ? LayerRole.UNKNOWN : r, texts, status, text(candidate.path("reason")),
                        held && holdCode != null && HOLD_CODES.contains(holdCode) ? holdCode : null, disagreed))
                .orElse(null);
    }

    private static Optional<LayerRole> layerRole(JsonNode node) {
        String value = text(node);
        return Arrays.stream(LayerRole.values()).filter(r -> r.name().equals(value)).findFirst();
    }

    /** L1 후보에 붙는 보류 코드(G2, G3, G5)와 워커가 미리 구성해 보거나 선 개체 수를 보고 붙이는 CAD_NO_INDOOR_LINK, CAD_NO_OUTDOOR_LINK, CAD_MIXED_LAYER. 그 밖의 값은 계약에 없어 null로 낸다. Set.of는 null 조회에서 예외를 던지므로 null을 먼저 거른다 */
    private static final Set<String> HOLD_CODES = Set.of("AI_NO_EVIDENCE", "AI_OUT_OF_DOMAIN", "AI_DISAGREE", "AI_NO_RESPONSE",
            "CAD_NO_INDOOR_LINK", "CAD_NO_OUTDOOR_LINK", "CAD_MIXED_LAYER");

    private static AiCandidateStatus status(JsonNode node) {
        String value = text(node);
        return Arrays.stream(AiCandidateStatus.values()).filter(s -> s.name().equals(value)).findFirst().orElse(null);
    }

    private static String text(JsonNode node) {
        return node.isString() ? node.asString() : null;
    }

    private static final TypeReference<Map<String, Integer>> COUNTS = new TypeReference<>() {
    };
    private static final TypeReference<List<String>> TEXTS = new TypeReference<>() {
    };

    /** 계통 스냅샷(worker/export/shd_tree.py 입력 모양)의 노드마다 부모에서 오는 구간이 하나씩 있다 */
    private SystemSummary summarize(AnalysisRepository.SystemRow s, UUID drawingId, List<SystemSummary.LengthSummary> lengths) {
        int[] counts = new int[2];
        JsonNode root = json.readTree(s.rootJson());
        count(root, counts);
        return new SystemSummary(s.systemKey(), s.outdoorTag(), comparisonKey(drawingId, s.equipment(), counts[0]),
                root.isNull() ? s.candidateIndoor() : counts[0], counts[1], lengths, null, s.pending(), s.held(),
                s.unconfirmed(), json.readTree(s.floorNames()).valueStream().filter(JsonNode::isString).map(JsonNode::asString).toList());
    }

    private @Nullable String comparisonKey(UUID drawingId, String equipment, int indoorCount) {
        if (indoorCount == 0 || drawingId == null) return null;
        String outdoor = null;
        var indoors = new java.util.TreeSet<String>();
        for (JsonNode node : json.readTree(equipment)) {
            String handle = node.path("handle").asString("");
            if (handle.isBlank() || handle.contains("|")) return null;
            if ("OUTDOOR".equals(node.path("kind").asString())) {
                if (outdoor != null) return null;
                outdoor = handle;
            } else if (!indoors.add(handle)) return null;
        }
        if (outdoor == null || indoors.contains(outdoor) || indoors.size() != indoorCount) return null;
        return Skeleton.sha256Hex(drawingId + "|" + outdoor + "|" + String.join("|", indoors));
    }

    private static void count(JsonNode node, int[] counts) {
        if (node.isMissingNode() || node.isNull()) {
            return;
        }
        counts[1]++;
        if ("INDOOR".equals(node.path("type").asString())) {
            counts[0]++;
        }
        for (JsonNode child : node.path("children")) {
            count(child, counts);
        }
    }

    @Operation(summary = "A04B 배관 잇기 정보 조회", description = "역할 확정 분석이 끝난 뒤 배관 묶음과 열린 끝, 장비 좌표를 mm 단위로 돌려준다.")
    @GetMapping("/api/analyses/{analysisId}/topology")
    @ErrorResponses({UNAUTHENTICATED, FORBIDDEN, NOT_FOUND, ANALYSIS_NOT_READY})
    TopologyView getTopology(@Parameter(example = Examples.ANALYSIS_ID) @PathVariable UUID analysisId,
                             @AuthenticationPrincipal LoginUser user) {
        AnalysisRepository.TopologySnapshot snapshot = analyses.readTopology(analysisId, user.id());
        AnalysisRepository.Row row = snapshot.analysis();
        JsonNode meta = row.topologyMetaJson() == null ? null : json.readTree(row.topologyMetaJson());
        int unmatchedLinks = meta == null ? 0 : meta.path("unmatchedLinkHints").asInt(0);
        int unmatchedUnits = meta == null ? 0 : meta.path("unmatchedUnitHints").asInt(0);
        List<TopologyBuilder.GraphEntry> entries = snapshot.graphs().stream()
                .map(g -> new TopologyBuilder.GraphEntry(g.systemKey(), json.readTree(g.graphJson())))
                .toList();
        return TopologyBuilder.build(entries, unmatchedLinks, unmatchedUnits, meta == null ? null : meta.path("pipeNotes"));
    }

    /** 워커가 배경 파일을 올린 뒤에만 topology_meta_json.background에 그 파일의 키(문자열)가 들어간다. 이 분석 아래의 키만 쓴다 */
    private String backgroundKey(UUID analysisId, AnalysisRepository.Row row) {
        if (row.topologyMetaJson() == null) {
            return null;
        }
        var node = json.readTree(row.topologyMetaJson()).path("background");
        String prefix = "analyses/%s/".formatted(analysisId);
        return node.isString() && node.asString().startsWith(prefix) ? node.asString() : null;
    }

    private boolean hasBackground(AnalysisRepository.Row row) {
        return backgroundKey(row.id(), row) != null;
    }

    @Operation(summary = "A04A 미리보기 배경(건축 선과 방 이름)", description = "preview.hasBackground가 false면 부르지 않는다. 분석이 끝난 뒤에는 바뀌지 않아 한 시간 캐시한다.")
    @GetMapping("/api/analyses/{analysisId}/background")
    @ErrorResponses({UNAUTHENTICATED, FORBIDDEN, NOT_FOUND, BACKGROUND_NOT_FOUND, ANALYSIS_NOT_READY})
    ResponseEntity<PreviewBackground> getBackground(@Parameter(example = Examples.ANALYSIS_ID) @PathVariable UUID analysisId,
                                                    @AuthenticationPrincipal LoginUser user) {
        access.requireAnalysisOwner(analysisId, user);
        AnalysisRepository.Row row = analyses.find(analysisId).orElseThrow(NotFoundException::new);
        if (row.state() != AnalysisState.REVIEW) {
            throw new ApiException(ANALYSIS_NOT_READY, Map.of("currentState", row.state().name()));
        }
        String key = backgroundKey(analysisId, row);
        if (key == null) {
            throw new ApiException(BACKGROUND_NOT_FOUND);
        }
        byte[] data = storage.readIfSmall(key, BACKGROUND_MAX_BYTES)
                .orElseThrow(() -> new ApiException(BACKGROUND_NOT_FOUND));
        return ResponseEntity.ok().cacheControl(CacheControl.maxAge(Duration.ofHours(1)).cachePrivate())
                .body(json.readValue(data, PreviewBackground.class));
    }
}
