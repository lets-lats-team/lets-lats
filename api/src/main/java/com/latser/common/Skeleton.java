package com.latser.common;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.HexFormat;
import java.util.UUID;

/** MS 골격의 임시 값과 요청 해시. 입력 해시 정규화(PR 10)가 오면 바뀐다. */
public final class Skeleton {

    /** V2__seed_user.sql이 넣는 사용자. 비밀번호가 없어 로그인할 수 없고 시험의 기본 사용자로만 쓴다 */
    public static final UUID SEED_USER = UUID.fromString("00000000-0000-0000-0000-000000000001");

    private Skeleton() {
    }

    /** 요청 본문 JSON의 SHA-256. 선택 키 정규화는 PR 10에서 한다 */
    public static String sha256Hex(String text) {
        return sha256Hex(text.getBytes(StandardCharsets.UTF_8));
    }

    public static String sha256Hex(byte[] data) {
        try {
            byte[] digest = MessageDigest.getInstance("SHA-256").digest(data);
            return HexFormat.of().formatHex(digest);
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }
}
