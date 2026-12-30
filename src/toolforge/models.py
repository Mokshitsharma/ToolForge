"""Data models shared by every stage of the forge pipeline."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

ParamLocation = Literal["path", "query", "header", "body"]
ParamType = Literal["string", "integer", "number", "boolean", "array", "object"]


class Param(BaseModel):
    name: str
    location: ParamLocation
    type: ParamType = "string"
    required: bool = False
    description: str = ""
    exploded: bool = False  # a query object sent as one parameter per property
    joined: bool = False  # a query array sent as one comma-separated value, not repeated
    bracketed: bool = False  # a form value sent as name[key]=value (deepObject)


class Endpoint(BaseModel):
    op_key: str  # unique, stable identifier (operationId or derived from method + path)
    method: str
    path: str
    summary: str = ""
    description: str = ""
    params: list[Param] = Field(default_factory=list)
    body_is_raw: bool = False  # True when the whole JSON body is one opaque `body` param
    body_is_form: bool = False  # sent as application/x-www-form-urlencoded, not JSON

    @property
    def read_only(self) -> bool:
        return self.method in {"GET", "HEAD", "OPTIONS"}


class AuthScheme(BaseModel):
    kind: Literal["none", "header", "query", "bearer"] = "none"
    name: str = ""  # header or query parameter name


class ApiSpec(BaseModel):
    title: str
    description: str = ""
    base_url: str = ""
    auth: AuthScheme = Field(default_factory=AuthScheme)
    endpoints: list[Endpoint]

    def endpoint(self, op_key: str) -> Endpoint | None:
        return next((e for e in self.endpoints if e.op_key == op_key), None)


# --- Tool plan: produced by the designer agent, consumed by codegen ---------------


class ToolDesign(BaseModel):
    name: str = Field(description="snake_case tool name, unique, at most 64 characters")
    op_key: str = Field(description="op_key of the endpoint this tool calls, copied exactly")
    description: str = Field(
        description="What the tool does and when an agent should use it, in 1-3 sentences"
    )
    params: list[str] = Field(
        description="Names of the endpoint params to expose. Must include every required param."
    )


class ToolPlan(BaseModel):
    server_name: str = Field(description="short snake_case name for the MCP server")
    summary: str = Field(description="one sentence describing what the server lets an agent do")
    tools: list[ToolDesign]


class ValidationReport(BaseModel):
    ok: bool
    errors: list[str] = Field(default_factory=list)
    tools_found: list[str] = Field(default_factory=list)


# --- Live testing ---------------------------------------------------------------------


class ToolCallRecord(BaseModel):
    tool: str
    arguments: dict
    ok: bool
    output: str  # truncated
    ms: int


class ToolVerdict(BaseModel):
    tool: str = Field(description="tool name")
    usable: bool = Field(description="could an agent use this tool to do its job?")
    problem: str = Field(
        description="if not usable: what is wrong with the tool's design (e.g. a missing "
        "parameter), in one sentence; empty string if usable"
    )


class TestReview(BaseModel):
    verdicts: list[ToolVerdict]


class TestReport(BaseModel):
    __test__ = False  # not a pytest test class

    calls: list[ToolCallRecord] = Field(default_factory=list)
    passed: list[str] = Field(default_factory=list)  # tools with at least one good call
    failed: list[str] = Field(default_factory=list)  # tools called, never succeeded
    skipped: list[str] = Field(default_factory=list)  # write tools, when writes aren't allowed
    design_issues: list[str] = Field(default_factory=list)  # fed back to the designer
    error: str = ""  # set when the tester itself crashed (rate limits, network)


# --- Security audit -------------------------------------------------------------------

Severity = Literal["high", "medium", "low"]


class AuditFinding(BaseModel):
    severity: Severity
    check: str
    tool: str = ""
    detail: str


class AuditReport(BaseModel):
    score: int  # 0-100
    findings: list[AuditFinding] = Field(default_factory=list)
    tools: int = 0
