"""One structured LLM call: (system, prompt, pydantic model) → validated instance.

Backends, first available wins:
  sdk — Anthropic SDK, key read from %USERPROFILE%\\.jp\\anthropic_api_key (never an env var
        in this project; see the machine CLAUDE.md). `messages.parse` validates the schema.
  cli — headless Claude Code (`claude -p --json-schema …`) on the developer's own subscription,
        no tools, no MCP, no settings — a plain model call.
Set JP_LLM=sdk|cli to force one. `jp auto` picks once per run: the subscription token, else the key.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from jp import DESKTOP, SECRETS

# Opus where the output decides or is read by an employer (scoring, CV tailoring, letters);
# Sonnet where it searches/summarises or drafts short guarded answers (briefs, form answers).
MODEL = "claude-opus-5-6"
FAST_MODEL = "claude-sonnet-5-6"
KEY_FILE = SECRETS / "anthropic_api_key"
# `claude setup-token` output (Claude subscription, ~1 year): lets `claude -p` run with nobody signed in
OAUTH_TOKEN_FILE = SECRETS / "claude_oauth_token"

T = TypeVar("T", bound=BaseModel)


class LLMError(RuntimeError):
    pass


class FatalLLMError(LLMError):
    """Usage limit, billing or sign-in: every further call would fail the same way, so a batch should stop."""


_FATAL = re.compile(r"hit your .{0,40}limit|(?:usage|session|weekly|spend|opus|sonnet) limit|out of (?:extra )?usage|"
                    r"credit|billing|authenticat|oauth|log ?in\b|logged in|invalid api key", re.I)


# Called with (model, usage) after every SDK response; the desktop app adds up the cost.
usage_hooks: list = []


def api_key() -> str | None:
    """The Anthropic API key: sealed with Windows DPAPI in the desktop app, else the plain file outside git."""
    if DESKTOP:
        from jp.desktop import keys

        return keys.load()
    return KEY_FILE.read_text(encoding="utf-8").strip() if KEY_FILE.exists() else None


def backend() -> str:
    if getattr(sys, "frozen", False):
        return "sdk"  # the installed app: only ever the person's own API key
    forced = os.environ.get("JP_LLM")
    if forced:
        if forced not in ("sdk", "cli"):
            raise LLMError(f"JP_LLM={forced!r}: use sdk or cli")
        return forced
    if DESKTOP or KEY_FILE.exists():
        return "sdk"  # the desktop app never uses a Claude login, only the person's own API key
    if shutil.which("claude"):
        return "cli"
    raise LLMError(f"no LLM available: put an API key in {KEY_FILE} or install Claude Code")


def structured(system: str, prompt: str, schema: type[T], *, effort: str = "medium", web: bool = False,
               model: str = MODEL) -> T:
    """`web=True` lets the model search and read public web pages (company research only)."""
    return (_sdk if backend() == "sdk" else _cli)(system, prompt, schema, effort, web, model)


WEB_TOOLS = [{"type": "web_search_20260209", "name": "web_search", "max_uses": 8},
             {"type": "web_fetch_20260209", "name": "web_fetch", "max_uses": 8}]


def _sdk(system: str, prompt: str, schema: type[T], effort: str, web: bool, model: str) -> T:
    """`messages.create` + `output_config.format`, parsed here. Not `messages.parse`: in anthropic 2.3.0 it
    validates EVERY text block against the schema, so a non-JSON text block between web-tool calls, a
    `pause_turn` or a `max_tokens` cut raised a pydantic error instead of being handled."""
    import anthropic

    key = api_key()
    if not key:  # never fall back to `claude -p` silently: unattended runs force JP_LLM=sdk
        raise FatalLLMError(f"API key file missing: {KEY_FILE.name}")
    client = anthropic.Anthropic(api_key=key, max_retries=4, timeout=600)
    fmt = {"type": "json_schema", "schema": anthropic.transform_schema(schema.model_json_schema())}
    kwargs = {"tools": WEB_TOOLS} if web else {}
    messages = [{"role": "user", "content": prompt}]
    for _ in range(4):  # server tools may pause a long turn; resume it
        try:
            resp = client.messages.create(
                model=model, max_tokens=16000, system=system, messages=messages,
                output_config={"effort": effort, "format": fmt}, **kwargs,
            )
        except anthropic.APIError as e:
            text = f"API error: {type(e).__name__}: {str(e)[:300]}"
            raise (FatalLLMError if _FATAL.search(text) else LLMError)(text) from e
        for hook in usage_hooks:
            hook(model, getattr(resp, "usage", None))
        if resp.stop_reason != "pause_turn":
            break
        messages = messages + [{"role": "assistant", "content": resp.content}]
    if resp.stop_reason == "refusal":
        raise LLMError(f"model declined: {resp.stop_details}")
    if resp.stop_reason in ("pause_turn", "max_tokens", "model_context_window_exceeded",
                            "schema_enforcement_failed"):
        raise LLMError(f"no complete answer (stop_reason={resp.stop_reason})")
    texts = [b.text for b in resp.content if b.type == "text" and b.text.strip()]
    if not texts:
        raise LLMError(f"no structured output (stop_reason={resp.stop_reason})")
    try:
        return schema.model_validate_json(texts[-1])
    except ValidationError as e:
        raise LLMError(f"answer did not match the schema: {str(e)[:300]}") from e


def claude_exe() -> str:
    """The real claude binary. On Windows `which` finds the npm `claude.cmd` shim, and cmd.exe cuts
    arguments at the first newline: the multi-line system prompt lost every flag after it
    (--tools / --allowedTools included), which is why web search was denied."""
    exe = shutil.which("claude")
    if exe and exe.lower().endswith(".cmd"):
        real = Path(exe).parent / "node_modules" / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe"
        if real.exists():
            return str(real)
    return exe


def _cli_env() -> dict:
    """The subscription token, if saved, goes to the child process only (never printed or logged)."""
    env = dict(os.environ)
    if OAUTH_TOKEN_FILE.exists():
        env["CLAUDE_CODE_OAUTH_TOKEN"] = OAUTH_TOKEN_FILE.read_text(encoding="utf-8").strip()
    return env


CLI_TIMEOUT = 900


def _cli(system: str, prompt: str, schema: type[T], effort: str, web: bool, model: str) -> T:
    exe = claude_exe()
    if not exe:
        raise FatalLLMError("claude CLI not found on PATH")
    # --allowedTools takes separate arguments; a comma-joined value leaves the tools denied in -p mode
    tools = ["--tools", "WebSearch,WebFetch", "--allowedTools", "WebSearch", "WebFetch"] if web else ["--tools", ""]
    cmd = [exe, "-p", "--output-format", "json", "--model", model, "--effort", effort,
           "--json-schema", json.dumps(schema.model_json_schema()),
           "--system-prompt", system,
           "--no-session-persistence", *tools, "--setting-sources", "", "--strict-mcp-config"]
    for attempt in range(2):
        try:
            proc = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8",
                                  timeout=CLI_TIMEOUT, env=_cli_env())
        except subprocess.TimeoutExpired:  # its own text repeats the whole command, prompts included
            raise LLMError(f"claude -p gave no answer in {CLI_TIMEOUT // 60} minutes") from None
        try:
            out = json.loads(proc.stdout)
        except json.JSONDecodeError:
            out = {"is_error": True, "result": (proc.stderr or proc.stdout).strip()[:300]}
        if web and out.get("permission_denials"):
            print(f"[jp.llm] web tools denied: {json.dumps(out['permission_denials'])[:300]}", file=sys.stderr)
        if not out.get("is_error") and out.get("structured_output") is not None:
            try:
                return schema.model_validate(out["structured_output"])
            except ValidationError as e:
                reason = f"answer did not match the schema: {str(e)[:200]}"
                continue
        reason = str(out.get("result"))
        if out.get("is_error") and _FATAL.search(reason):  # not a glitch: retrying will not help
            raise FatalLLMError(f"claude -p failed (exit {proc.returncode}): {reason[:300]}")
    raise LLMError(f"claude -p failed (exit {proc.returncode}): {reason[:300]}")
