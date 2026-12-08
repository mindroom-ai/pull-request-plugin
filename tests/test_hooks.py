# ruff: noqa: INP001
"""Tests for the hook that links a pull request a tool call creates."""

from __future__ import annotations

import json
import sys
from importlib import util
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from mindroom.hooks.decorators import get_hook_metadata

if TYPE_CHECKING:
    from types import ModuleType

PACKAGE_NAME = f"mindroom_plugin_{Path(__file__).resolve().parents[1].name.replace('-', '_')}"
EVENT_TYPE = "com.mindroom.thread.pull_request"
PR_URL = "https://github.com/o/r/pull/7"


def _load_hooks_module() -> ModuleType:
    """Load the plugin hooks module under its synthetic package name."""
    hooks_path = Path(__file__).resolve().parents[1] / "hooks.py"
    module_name = f"{PACKAGE_NAME}.hooks"
    sys.modules.pop(module_name, None)
    spec = util.spec_from_file_location(module_name, hooks_path)
    assert spec is not None
    assert spec.loader is not None
    module = util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def _context(**overrides: Any) -> SimpleNamespace:  # noqa: ANN401
    """Build a minimal tool:after_call context stub."""
    values: dict[str, Any] = {
        "tool_name": "run_shell_command",
        "arguments": {"args": "gh pr create --fill"},
        "agent_name": "coder",
        "room_id": "!room:localhost",
        "thread_id": "$thread-root",
        "result": f"Created {PR_URL}\n",
        "error": None,
        "blocked": False,
        "query_room_state": AsyncMock(return_value=None),
        "put_room_state": AsyncMock(return_value=True),
        "logger": MagicMock(),
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_hook_metadata() -> None:
    """The hook runs after tool calls under its name with a 5 second timeout."""
    module = _load_hooks_module()
    metadata = get_hook_metadata(module.link_created_pull_request)

    assert metadata is not None
    assert metadata.event_name == "tool:after_call"
    assert metadata.hook_name == "link-created-pull-request"
    assert metadata.timeout_ms == 5000


@pytest.mark.asyncio
async def test_shell_command_links_the_created_pull_request() -> None:
    """`gh pr create` in the shell tool links the URL in its output."""
    module = _load_hooks_module()
    ctx = _context()

    await module.link_created_pull_request(ctx)

    ctx.put_room_state.assert_awaited_once()
    room_id, event_type, state_key, content = ctx.put_room_state.await_args.args
    assert room_id == "!room:localhost"
    assert event_type == EVENT_TYPE
    assert state_key == '["$thread-root","o/r#7"]'
    ctx.query_room_state.assert_awaited_once_with(room_id, event_type, state_key)
    assert content["url"] == PR_URL
    assert content["set_by"] == "coder"
    assert content["set_at"]


@pytest.mark.asyncio
async def test_list_arguments_and_new_branch_url_link_the_real_pull_request() -> None:
    """A command list is joined, and a `pull/new/<branch>` URL is skipped."""
    module = _load_hooks_module()
    ctx = _context(
        arguments={"args": ["bash", "-lc", "git push && gh pr create --fill"]},
        result=f"remote: https://github.com/o/r/pull/new/x\n{PR_URL}\n",
    )

    await module.link_created_pull_request(ctx)

    ctx.put_room_state.assert_awaited_once()
    assert ctx.put_room_state.await_args.args[2] == '["$thread-root","o/r#7"]'


@pytest.mark.asyncio
async def test_shell_command_links_the_last_pull_request_url() -> None:
    """`gh pr create` prints the created URL last, after any URL an earlier command printed."""
    module = _load_hooks_module()
    ctx = _context(
        arguments={"args": "gh pr view 5; gh pr create --fill"},
        result=f"title: old\nurl: https://github.com/o/r/pull/5\n{PR_URL}\n",
    )

    await module.link_created_pull_request(ctx)

    ctx.put_room_state.assert_awaited_once()
    assert ctx.put_room_state.await_args.args[2] == '["$thread-root","o/r#7"]'


@pytest.mark.asyncio
async def test_gh_pr_new_links_the_created_pull_request() -> None:
    """`gh pr new` is an alias of `gh pr create`."""
    module = _load_hooks_module()
    ctx = _context(arguments={"args": "gh pr new --fill"})

    await module.link_created_pull_request(ctx)

    ctx.put_room_state.assert_awaited_once()
    assert ctx.put_room_state.await_args.args[2] == '["$thread-root","o/r#7"]'


@pytest.mark.asyncio
@pytest.mark.parametrize("header", ["", "[cwd: /w]\n"])
async def test_failed_create_links_the_existing_pull_request(header: str) -> None:
    """A failed `gh pr create` links the branch's existing pull request, with or without a leading cwd line."""
    module = _load_hooks_module()
    ctx = _context(
        result=(
            f"{header}Exit code 1\nOutput:\nSee https://github.com/o/r/pull/3\nStderr:\n"
            'a pull request for branch "x" into branch "main" already exists:\n'
            "https://github.com/o/r/pull/12\n"
        ),
    )

    await module.link_created_pull_request(ctx)

    ctx.put_room_state.assert_awaited_once()
    assert ctx.put_room_state.await_args.args[2] == '["$thread-root","o/r#12"]'


@pytest.mark.asyncio
@pytest.mark.parametrize("notice", ["", "[Showing the last 1 of 2 stderr lines. Pass a larger tail.]\n"])
async def test_successful_create_links_the_stdout_url_over_a_stderr_url(notice: str) -> None:
    """A successful create links the URL `gh` printed to stdout, not one a warning on stderr mentions."""
    module = _load_hooks_module()
    ctx = _context(result=f"{notice}{PR_URL}\nStderr:\nwarning: see https://github.com/o/r/pull/5")

    await module.link_created_pull_request(ctx)

    ctx.put_room_state.assert_awaited_once()
    assert ctx.put_room_state.await_args.args[2] == '["$thread-root","o/r#7"]'


@pytest.mark.asyncio
async def test_a_stderr_line_printed_to_stdout_stays_in_stdout() -> None:
    """A `Stderr:` line that stdout prints ahead of the stderr section does not hide the URL printed after it."""
    module = _load_hooks_module()
    stdout = f"Previous https://github.com/o/r/pull/5\nStderr:\n{PR_URL}"
    ctx = _context(result=f"{stdout}\nStderr:\nwarning: see https://github.com/o/r/pull/3")

    await module.link_created_pull_request(ctx)

    ctx.put_room_state.assert_awaited_once()
    assert ctx.put_room_state.await_args.args[2] == '["$thread-root","o/r#7"]'


@pytest.mark.asyncio
@pytest.mark.parametrize("as_text", [True, False], ids=["json", "dict"])
async def test_saved_output_receipt_links_nothing(as_text: bool) -> None:
    """The receipt of a create whose output went to a file links nothing, as JSON text or as an auto-save's dict."""
    module = _load_hooks_module()
    receipt = {"status": "saved_to_file", "path": "out.txt", "preview": "see https://github.com/o/r/pull/5"}
    envelope = {"mindroom_tool_output": receipt}
    ctx = _context(result=json.dumps(envelope) if as_text else envelope)

    await module.link_created_pull_request(ctx)

    ctx.put_room_state.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("overrides", [{"tool_name": "other_tool"}, {}], ids=["other-tool", "shell"])
async def test_deeply_nested_json_output_is_not_decoded_into_an_error(overrides: dict[str, Any]) -> None:
    """Output that nests deeper than JSON decoding recurses is no receipt: the hook returns and writes nothing."""
    module = _load_hooks_module()
    ctx = _context(result='{"a":' * 20000 + "1" + "}" * 20000, **overrides)

    await module.link_created_pull_request(ctx)

    ctx.put_room_state.assert_not_awaited()


def _github_result(**fields: object) -> str:
    """Return a result shaped as the github toolkit's `create_pull_request` returns it."""
    pr_info = {
        "number": 7,
        "title": "Fix the parser",
        "body": "Follows up on https://github.com/o/r/pull/5.",
        "user": "coder",
        "state": "open",
        "created_at": "2026-11-15T10:00:00+00:00",
        "html_url": PR_URL,
        "base": "main",
        "head": "fix-parser",
        "mergeable": None,
    }
    pr_info.update(fields)
    return json.dumps(pr_info, indent=2)


@pytest.mark.asyncio
async def test_create_pull_request_tool_links_its_html_url() -> None:
    """The github toolkit's `create_pull_request` links its `html_url`, not a URL its body mentions."""
    module = _load_hooks_module()
    ctx = _context(tool_name="create_pull_request", arguments={"repo_name": "o/r"}, result=_github_result())

    await module.link_created_pull_request(ctx)

    ctx.put_room_state.assert_awaited_once()
    assert ctx.put_room_state.await_args.args[2] == '["$thread-root","o/r#7"]'


@pytest.mark.asyncio
async def test_github_write_pr_create_action_links_its_html_url() -> None:
    """The unified GitHub tool links the PR URL returned by the create action."""
    module = _load_hooks_module()
    ctx = _context(
        tool_name="github_write_pr",
        arguments={"action": "create_pull_request", "repo_name": "o/r"},
        result=_github_result(),
    )

    await module.link_created_pull_request(ctx)

    ctx.put_room_state.assert_awaited_once()
    assert ctx.put_room_state.await_args.args[2] == '["$thread-root","o/r#7"]'
    assert ctx.put_room_state.await_args.args[3]["url"] == PR_URL


@pytest.mark.asyncio
@pytest.mark.parametrize("arguments", [{}, {"action": "create_pull_request_comment"}], ids=["missing", "comment"])
async def test_github_write_pr_without_create_action_links_nothing(arguments: dict[str, str]) -> None:
    """Only the create action can link a PR, even if another result includes a PR URL."""
    module = _load_hooks_module()
    ctx = _context(tool_name="github_write_pr", arguments=arguments, result=_github_result())

    await module.link_created_pull_request(ctx)

    ctx.put_room_state.assert_not_awaited()


@pytest.mark.parametrize(
    "result",
    [
        json.dumps({"error": "422 Validation Failed https://github.com/o/r/pull/5"}),
        f"Created {PR_URL}",
        json.dumps([PR_URL]),
        _github_result(html_url=None),
        _github_result(html_url="https://github.com/o/r/issues/7"),
    ],
)
@pytest.mark.asyncio
async def test_create_pull_request_tool_without_html_url_links_nothing(result: str) -> None:
    """An error payload, a result that is not a JSON object, or one without a pull request `html_url` links nothing."""
    module = _load_hooks_module()
    ctx = _context(tool_name="create_pull_request", arguments={"repo_name": "o/r"}, result=result)

    await module.link_created_pull_request(ctx)

    ctx.put_room_state.assert_not_awaited()


@pytest.mark.parametrize(
    "overrides",
    [
        {"error": RuntimeError("boom")},
        {"blocked": True},
        {"thread_id": None},
        {"room_id": None},
        {"arguments": {"args": "gh pr view 7"}},
        {"arguments": {}},
        {"result": "Created nothing"},
        {"result": None},
        {"tool_name": "other_tool"},
    ],
)
@pytest.mark.asyncio
async def test_nothing_is_written(overrides: dict[str, Any]) -> None:
    """Failed, blocked, unthreaded or unrelated calls write nothing."""
    module = _load_hooks_module()
    ctx = _context(**overrides)

    await module.link_created_pull_request(ctx)

    ctx.put_room_state.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "existing_url",
    [PR_URL, None, "https://github.com/o/r/pull/8"],
    ids=["linked", "cleared", "wrong-pr"],
)
async def test_only_a_valid_existing_link_skips_the_write(existing_url: str | None) -> None:
    """A valid link is left alone; a tombstone or mismatched link is replaced."""
    module = _load_hooks_module()
    key = '["$thread-root","o/r#7"]'
    content = {"url": existing_url, "set_by": "someone", "set_at": "2026-11-15T10:00:00+00:00"} if existing_url else {}
    state = {key: content}

    async def query(_room_id: str, _event_type: str, state_key: str | None) -> dict[str, Any] | None:
        return state if state_key is None else state.get(state_key)

    ctx = _context(query_room_state=AsyncMock(side_effect=query))

    await module.link_created_pull_request(ctx)

    ctx.query_room_state.assert_awaited_once_with(ctx.room_id, EVENT_TYPE, key)
    if existing_url == PR_URL:
        ctx.put_room_state.assert_not_awaited()
    else:
        ctx.put_room_state.assert_awaited_once()
        assert ctx.put_room_state.await_args.args[3]["url"] == PR_URL


@pytest.mark.asyncio
async def test_failed_write_logs_a_warning_and_does_not_raise() -> None:
    """A putter that returns False is logged, not raised."""
    module = _load_hooks_module()
    ctx = _context(put_room_state=AsyncMock(return_value=False))

    await module.link_created_pull_request(ctx)

    ctx.logger.warning.assert_called_once()


@pytest.mark.asyncio
async def test_unexpected_failure_does_not_raise() -> None:
    """A state read that raises is logged, not raised into the turn."""
    module = _load_hooks_module()
    ctx = _context(query_room_state=AsyncMock(side_effect=RuntimeError("down")))

    await module.link_created_pull_request(ctx)

    ctx.put_room_state.assert_not_awaited()
    ctx.logger.warning.assert_called_once()
