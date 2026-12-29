"""The API serves the Agent's `provider` MCP application at /mcp (ADR 0015)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from unittest.mock import patch

import pytest
from adapter import provider
from fastapi.testclient import TestClient

PROJECT_AGENT_TOOL_NAMES = provider.module("agent_tools").PROJECT_AGENT_TOOL_NAMES
PROJECT_AGENT_TOOLS = provider.module("agent_tools").PROJECT_AGENT_TOOLS

PERSON_UID = "77777777-7777-4777-8777-777777777777"
MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
SUBMITTED_SECRET = "SECRET-LOOKING-VALUE-9911"


def requester(uid: str = PERSON_UID, **claims: object) -> dict[str, object]:
    """The platform's identity-only statement about the person an Agent's call works for."""
    return {"sub": uid, "is_organization_admin": False, **claims}


@pytest.fixture
def mcp_client() -> Iterator[TestClient]:
    """The application with its lifespan running, which starts the MCP session manager.

    Hosted callers make the process look like a deployment, so the lifespan's Markets API start is
    replaced too: no test reaches the platform.
    """
    create_app = provider.module("api.app.main").create_app

    with (
        patch(f"{provider.package}.dependencies.prewarm_dependencies"),
        patch(f"{provider.package}.runtime.start_markets_engine"),
        TestClient(create_app()) as client,
    ):
        yield client


def rpc(client: TestClient, method: str, params: dict, headers: dict[str, str]):
    return client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
        headers={**MCP_HEADERS, **headers},
    )


def call_tool(client: TestClient, name: str, arguments: dict, headers: dict[str, str]):
    response = rpc(client, "tools/call", {"name": name, "arguments": arguments}, headers)
    assert response.status_code == 200
    result = response.json()["result"]
    return result, json.loads(result["content"][0]["text"])


def test_create_app_installs_mcp_inside_the_request_identity(clean_identity_environment) -> None:
    create_app = provider.module("api.app.main").create_app

    app = create_app()

    assert app.state.mainsequence_request_identity["installed"] is True
    assert app.state.mainsequence_mcp["path"] == "/mcp"
    assert app.state.mainsequence_mcp["stateless"] is True


def test_mcp_lists_the_project_tool_catalog(local_caller, mcp_client) -> None:
    response = rpc(mcp_client, "tools/list", {}, local_caller.headers)

    assert response.status_code == 200
    tools = response.json()["result"]["tools"]
    assert tuple(tool["name"] for tool in tools) == PROJECT_AGENT_TOOL_NAMES
    by_name = {tool["name"]: tool for tool in tools}
    for definition in PROJECT_AGENT_TOOLS:
        listed = by_name[definition.name]
        assert listed["inputSchema"]["type"] == "object"
        assert listed["inputSchema"] == definition.parameters
        assert listed["annotations"]["readOnlyHint"] is (definition.execution_mode == "parallel")


def test_mcp_preserves_legacy_initialization(local_caller, mcp_client) -> None:
    response = rpc(
        mcp_client,
        "initialize",
        {
            "protocolVersion": "2025-11-25",
            "capabilities": {},
            "clientInfo": {"name": f"{provider.name}-upgrade-test", "version": "1"},
        },
        local_caller.headers,
    )

    assert response.status_code == 200
    result = response.json()["result"]
    assert result["serverInfo"]["name"] == provider.name
    assert "tools" in result["capabilities"]
    assert not result["capabilities"].get("extensions")


def test_modern_mcp_discovery_advertises_the_skills_extension(local_caller, mcp_client) -> None:
    response = rpc(
        mcp_client,
        "server/discover",
        {
            "_meta": {
                "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                "io.modelcontextprotocol/clientCapabilities": {
                    "extensions": {"io.modelcontextprotocol/skills": {}}
                },
            }
        },
        {
            **local_caller.headers,
            "MCP-Protocol-Version": "2026-07-28",
            "Mcp-Method": "server/discover",
        },
    )
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    assert "io.modelcontextprotocol/skills" in result["capabilities"]["extensions"]


@pytest.mark.parametrize(
    ("method", "params"),
    [
        ("skills/list", {}),
        ("skills/get", {"uri": f"skill://{provider.name}-account-workflow/SKILL.md"}),
        ("resources/read", {"uri": f"skill://{provider.name}-account-workflow/SKILL.md"}),
    ],
)
def test_mcp_skill_operations_require_authentication(local_caller, mcp_client, method, params):
    assert rpc(mcp_client, method, params, {}).status_code == 401


def test_mcp_refuses_a_request_without_an_authenticated_caller(local_caller, mcp_client) -> None:
    assert rpc(mcp_client, "tools/list", {}, {}).status_code == 401


def test_key_requests_belong_to_the_person_an_agent_call_works_for(hosted_caller, mcp_client):
    created: list[dict] = []

    def start(**kwargs):
        created.append(kwargs)
        return {"key_request": {"uid": "request-uid"}, "site_url": None, "instructions": "..."}

    with patch(
        f"{provider.package}.api.app.services.account_key_requests.start_registration_key_request",
        side_effect=start,
    ):
        # The Agent is the caller; the platform names the person as the requester.
        agent_call, _ = call_tool(
            mcp_client,
            f"{provider.name}_account_key_request",
            {"operation": "start_registration", "environment": "live", "account_name": "Main"},
            hosted_caller.headers(requester=requester()),
        )
        # A person calling directly is both the caller and the acting user.
        direct_call, _ = call_tool(
            mcp_client,
            f"{provider.name}_account_key_request",
            {"operation": "start_registration"},
            hosted_caller.headers(),
        )

    assert agent_call["isError"] is False and direct_call["isError"] is False
    assert created == [
        {"requester_uid": PERSON_UID, "environment": "live", "account_name": "Main"},
        {"requester_uid": hosted_caller.uid, "environment": "paper", "account_name": None},
    ]


@pytest.mark.parametrize("tool_name", [f"{provider.name}_place_order", SUBMITTED_SECRET])
def test_mcp_reports_an_unknown_tool_without_echoing_its_name(
    local_caller, mcp_client, tool_name
) -> None:
    result, body = call_tool(mcp_client, tool_name, {}, local_caller.headers)

    assert result["isError"] is True
    assert body["code"] == "unknown_tool"
    assert tool_name not in json.dumps(result)
    assert body["retryable"] is False


def test_an_agent_call_whose_requester_lists_teams_is_refused(hosted_caller, mcp_client) -> None:
    """The requester statement is identity-only too (ADR-0052); a Team list is never trusted."""
    with patch(
        f"{provider.package}.api.app.services.account_key_requests.start_registration_key_request",
        side_effect=AssertionError("a refused requester reached the tool"),
    ):
        response = rpc(
            mcp_client,
            "tools/call",
            {
                "name": f"{provider.name}_account_key_request",
                "arguments": {"operation": "start_registration"},
            },
            hosted_caller.headers(requester=requester(team_uids=[])),
        )

    assert response.status_code == 401
