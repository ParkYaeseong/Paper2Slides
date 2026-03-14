from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from api.auth import claims_to_user
from api.auth import OIDCSettings
from api.auth import _claims_match_expected_client
from api.auth import issue_session_cookie
from api.auth import verify_session_cookie


def test_claims_to_user_maps_paper2slides_roles():
    claims = {
        "sub": "user-123",
        "email": "slides@kribb.re.kr",
        "preferred_username": "slides@kribb.re.kr",
        "name": "Slides User",
        "resource_access": {
            "paper2slides": {"roles": ["paper2slides-admin"]},
        },
    }

    user = claims_to_user(claims)

    assert user["sub"] == "user-123"
    assert user["email"] == "slides@kribb.re.kr"
    assert user["username"] == "slides@kribb.re.kr"
    assert user["name"] == "Slides User"
    assert user["role"] == "admin"


def test_session_cookie_round_trip():
    token = issue_session_cookie(
        b"test-secret",
        {
            "sub": "user-123",
            "username": "slides@kribb.re.kr",
            "email": "slides@kribb.re.kr",
            "name": "Slides User",
            "role": "user",
        },
        ttl_s=3600,
    )

    payload = verify_session_cookie(b"test-secret", token)

    assert payload is not None
    assert payload["sub"] == "user-123"
    assert payload["role"] == "user"


def test_claims_match_expected_client_accepts_keycloak_azp_fallback():
    settings = OIDCSettings(
        issuer="https://sso.k-biofoundrycopilot.duckdns.org/realms/kbf",
        client_id="paper2slides",
        audience="paper2slides",
        scopes="openid profile email",
        provider_name="KBF SSO",
        jwks_url=None,
        algorithms=("RS256",),
    )

    claims = {
        "iss": settings.issuer,
        "sub": "user-123",
        "aud": "account",
        "azp": "paper2slides",
    }

    assert _claims_match_expected_client(claims, settings) is True


def test_claims_match_expected_client_rejects_other_client():
    settings = OIDCSettings(
        issuer="https://sso.k-biofoundrycopilot.duckdns.org/realms/kbf",
        client_id="paper2slides",
        audience="paper2slides",
        scopes="openid profile email",
        provider_name="KBF SSO",
        jwks_url=None,
        algorithms=("RS256",),
    )

    claims = {
        "iss": settings.issuer,
        "sub": "user-123",
        "aud": "account",
        "azp": "unrelated-client",
    }

    assert _claims_match_expected_client(claims, settings) is False
