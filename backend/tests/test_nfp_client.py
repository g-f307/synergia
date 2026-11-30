import asyncio
import json

import httpx
import pytest


def config(**changes):
    from app.nfp_client import NfpConfig

    return NfpConfig.from_environment(
        {
            "NFP_ENABLED": "true",
            "NFP_BASE_URL": "https://nfp.synthetic.invalid:8001",
            "NFP_TOKEN": "synthetic-only-never-real",
            **changes,
        }
    )


def fetch(handler, **changes):
    from app.nfp_client import NfpClient

    async def run():
        async with NfpClient(
            config(**changes), transport=httpx.MockTransport(handler)
        ) as client:
            return await client.request("organizations")

    return asyncio.run(run())


def test_disabled_configuration_needs_no_credentials():
    from app.nfp_client import NfpConfig

    assert not NfpConfig.from_environment({}).enabled


@pytest.mark.parametrize(
    "changes",
    [
        {"NFP_TOKEN": ""},
        {"NFP_BASE_URL": "http://unapproved.invalid"},
        {"NFP_BASE_URL": "https://user:password@nfp.invalid"},
        {"NFP_BASE_URL": "https://nfp.invalid/path"},
        {"NFP_BASE_URL": "https://nfp.invalid:bad"},
        {"NFP_BASE_URL": "https://*.invalid"},
        {"NFP_BASE_URL": "https://bad-.synthetic.invalid"},
        {"NFP_MAX_BYTES": "0"},
        {"NFP_ATTEMPTS": "4"},
        {"NFP_CONNECT_TIMEOUT": "nan"},
    ],
)
def test_invalid_configuration_cannot_send_credentials(changes):
    from app.nfp_contract import NfpError

    with pytest.raises(NfpError, match="configuration"):
        config(**changes)


def test_http_requires_explicit_matching_approved_origin():
    assert config(
        NFP_BASE_URL="http://nfp.synthetic.invalid:8001",
        NFP_HTTP_APPROVED_ORIGIN="http://nfp.synthetic.invalid:8001",
    ).enabled


def test_bearer_uses_only_fixed_route_and_json_format():
    def handler(request):
        assert (
            str(request.url)
            == "https://nfp.synthetic.invalid:8001/api/v1/common/user-org?format=json"
        )
        assert request.headers["Authorization"] == "Bearer synthetic-only-never-real"
        return httpx.Response(200, json=[{"codeValue": "SYN-A"}])

    result = fetch(handler)
    assert result.document == [{"codeValue": "SYN-A"}]
    assert len(result.sha256) == 64


def test_redirect_is_not_followed_and_error_does_not_contain_secret():
    from app.nfp_contract import NfpError

    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(307, headers={"Location": "https://attacker.invalid"})

    with pytest.raises(NfpError, match="nfp_redirect") as exc:
        fetch(handler)
    assert len(requests) == 1
    assert "synthetic-only" not in str(exc.value)


@pytest.mark.parametrize(
    "status,code,retryable",
    [
        (401, "nfp_credentials", False),
        (403, "nfp_forbidden", False),
        (429, "nfp_rate_limited", True),
        (500, "nfp_upstream", True),
        (400, "nfp_request_rejected", False),
    ],
)
def test_http_failures_have_closed_codes(status, code, retryable):
    from app.nfp_contract import NfpError

    with pytest.raises(NfpError) as exc:
        fetch(lambda request: httpx.Response(status, text="PRIVATE TOKEN"))
    assert exc.value.code == code
    assert exc.value.retryable == retryable
    assert "PRIVATE" not in str(exc.value)


@pytest.mark.parametrize("body", [b"{", b'{"key":1,"key":2}', b'{"key":NaN}'])
def test_invalid_json_is_not_accepted(body):
    from app.nfp_contract import NfpError

    with pytest.raises(NfpError, match="nfp_json"):
        fetch(lambda request: httpx.Response(200, content=body))


def test_decompressed_response_limit_is_enforced():
    import gzip

    from app.nfp_contract import NfpError

    with pytest.raises(NfpError, match="nfp_response_limit"):
        fetch(
            lambda request: httpx.Response(
                200,
                content=gzip.compress(json.dumps(["x" * 2000]).encode()),
                headers={"Content-Encoding": "gzip"},
            ),
            NFP_MAX_BYTES="1024",
        )


def test_slow_stream_is_stopped_by_total_deadline():
    from app.nfp_contract import NfpError

    class SlowStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            while True:
                yield b" "
                await asyncio.sleep(0.02)

    with pytest.raises(NfpError, match="nfp_timeout"):
        fetch(
            lambda request: httpx.Response(200, stream=SlowStream()),
            NFP_ATTEMPT_DEADLINE="0.05",
        )


def test_no_socket_exception_details_escape():
    from app.nfp_contract import NfpError

    def handler(request):
        raise httpx.ConnectError("PRIVATE TOKEN", request=request)

    with pytest.raises(NfpError, match="nfp_network") as exc:
        fetch(handler)
    assert str(exc.value) == "nfp_network"


def test_zero_port_is_not_accepted_as_an_implicit_default():
    from app.nfp_contract import NfpError

    with pytest.raises(NfpError, match="configuration"):
        config(NFP_BASE_URL="https://nfp.synthetic.invalid:0")
