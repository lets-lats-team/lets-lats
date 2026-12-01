-- 인증(PR 8) 전까지 모든 요청을 처리하는 시드 사용자. 구조는 바꾸지 않고 데이터만 넣는다
INSERT INTO app_user (id, auth_subject, role)
VALUES ('00000000-0000-0000-0000-000000000001', 'seed-user', 'USER');
