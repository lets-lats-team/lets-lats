package com.latser.auth;

import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.AuthenticatedPrincipal;
import org.springframework.security.core.authority.SimpleGrantedAuthority;

import java.io.Serial;
import java.io.Serializable;
import java.util.List;
import java.util.UUID;

/**
 * 세션에 저장하는 로그인한 사용자. Spring Session이 getName()을 spring_session.principal_name에 쓰므로
 * 로그인 아이디를 돌려준다(운영자가 그 사용자의 세션을 지울 때 쓴다).
 */
public record LoginUser(UUID id, String loginId, String displayName, Role role)
        implements AuthenticatedPrincipal, Serializable {

    @Serial
    private static final long serialVersionUID = 1L;

    @Override
    public String getName() {
        return loginId;
    }

    public UsernamePasswordAuthenticationToken authentication() {
        return UsernamePasswordAuthenticationToken.authenticated(this, null,
                List.of(new SimpleGrantedAuthority("ROLE_" + role.name())));
    }

    CurrentUser view() {
        return new CurrentUser(id, loginId, displayName, role);
    }
}
