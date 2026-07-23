import time

import jwt
import pytest
from fastapi import HTTPException


class TestJWTMiddleware:
    def test_create_and_validate_token(self):
        from src.gateway.auth.jwt_middleware import create_token

        token = create_token(
            tenant_id="test-tenant",
            user_id="test-user",
            extra_claims={"role": "admin"},
        )
        assert token is not None
        assert isinstance(token, str)

        decoded = jwt.decode(
            token,
            "dev-secret-change-in-prod",
            algorithms=["HS256"],
            options={"verify_exp": True},
        )
        assert decoded["tenant_id"] == "test-tenant"
        assert decoded["sub"] == "test-user"
        assert decoded["role"] == "admin"

    def test_token_contains_required_claims(self):
        from src.gateway.auth.jwt_middleware import create_token

        token = create_token(tenant_id="t1", user_id="u1")
        decoded = jwt.decode(
            token,
            "dev-secret-change-in-prod",
            algorithms=["HS256"],
            options={"verify_exp": False},
        )

        assert decoded["sub"] == "u1"
        assert decoded["tenant_id"] == "t1"
        assert decoded["iss"] == "multi-tenant-api-gateway"
        assert "iat" in decoded
        assert "exp" in decoded

    def test_invalid_token_raises(self):
        from src.gateway.auth.jwt_middleware import validate_token

        fastapi_request = _make_request("Bearer invalid-token")

        with pytest.raises(HTTPException) as exc:
            import asyncio

            asyncio.run(validate_token(fastapi_request, None))

        assert exc.value.status_code == 401

    def test_expired_token_raises(self):
        from src.gateway.auth.jwt_middleware import validate_token

        token = jwt.encode(
            {
                "sub": "u1",
                "tenant_id": "t1",
                "exp": int(time.time()) - 3600,
                "iat": int(time.time()) - 7200,
            },
            "dev-secret-change-in-prod",
            algorithm="HS256",
        )

        fastapi_request = _make_request(f"Bearer {token}")

        with pytest.raises(HTTPException) as exc:
            import asyncio

            asyncio.run(validate_token(fastapi_request, None))

        assert exc.value.status_code == 401


def _make_request(auth_header):
    class MockRequest:
        class State:
            pass

        def __init__(self):
            self.state = self.State()
            self.headers = {"authorization": auth_header}

    return MockRequest()
