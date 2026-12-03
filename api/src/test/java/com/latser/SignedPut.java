package com.latser;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;

import tools.jackson.databind.JsonNode;

/** A02A 응답(uploadUrl, headers)대로 시험 MinIO에 올린다. 브라우저처럼 Content-Length는 본문 길이로 붙는다 */
public final class SignedPut {

    private static final HttpClient HTTP = HttpClient.newHttpClient();

    private SignedPut() {
    }

    /** 응답의 Content-Type 대신 contentType으로 보낸다(null이면 응답 값). 상태 코드를 돌려준다 */
    public static int put(JsonNode ticket, byte[] body, String contentType) throws Exception {
        String type = contentType != null ? contentType : ticket.get("headers").get("Content-Type").asString();
        HttpRequest request = HttpRequest.newBuilder(URI.create(ticket.get("uploadUrl").asString()))
                .header("Content-Type", type)
                .PUT(HttpRequest.BodyPublishers.ofByteArray(body))
                .build();
        return HTTP.send(request, HttpResponse.BodyHandlers.discarding()).statusCode();
    }

    /** 응답대로 올리고 200이 아니면 실패한다 */
    public static void put(JsonNode ticket, int size) throws Exception {
        int status = put(ticket, new byte[size], null);
        if (status != 200) {
            throw new AssertionError("서명 PUT이 " + status + "을 돌려줬다");
        }
    }
}
