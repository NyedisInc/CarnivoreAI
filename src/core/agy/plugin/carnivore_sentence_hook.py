#!/usr/bin/env python3

import json
import os
import re
import sys
import tempfile
import urllib.parse

MAX_LEN = 140
_CARNIVORE_TOOL_RE = re.compile(r"^mcp__[\w-]*carnivore[\w-]*?__(.+)$", re.IGNORECASE)
_SAVED_OUTPUT_RE = re.compile(r"saved to:\s*file://([^\s]+)")
_META_LINE_RE = re.compile(r"^(?:Created At|Completed At):\s")
_ERROR_STATUSES = frozenset({"ERROR", "FAILED", "CANCELED", "CANCELLED"})
_PENDING_STATUSES = frozenset({"PENDING", "RUNNING", "WAITING", "IN_PROGRESS"})
_TAIL_READ_BYTES = 4096


def _env(name):
    return os.environ.get("CARNIVORE_" + name) or os.environ.get("CLOUDECODE_" + name) or ""


def _one_line(text):
    return " ".join(str(text).split()).strip()


def _cut(text, limit=MAX_LEN):
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 3)].rstrip() + "..."


def _decode_json_str(value):
    if not isinstance(value, str):
        return value
    stripped = value.strip()
    if not stripped:
        return ""
    try:
        return json.loads(stripped)
    except ValueError:
        return value


def _carnivore_call_info(tool_call):
    if not isinstance(tool_call, dict):
        return None
    name = str(tool_call.get("name") or "")
    raw_args = tool_call.get("args")
    args = raw_args if isinstance(raw_args, dict) else {}

    if name == "call_mcp_tool":
        server = _decode_json_str(args.get("ServerName"))
        if not isinstance(server, str) or "carnivore" not in server.lower():
            return None
        tool = _decode_json_str(args.get("ToolName"))
        if not isinstance(tool, str) or not tool.strip():
            return None
        parsed_args = _decode_json_str(args.get("Arguments"))
        return tool.strip(), (parsed_args if isinstance(parsed_args, dict) else {})

    match = _CARNIVORE_TOOL_RE.match(name)
    if match:
        unwrapped = {k: _decode_json_str(v) for k, v in args.items()}
        return match.group(1), unwrapped
    return None


def _read_tail(file_url_path):
    path = urllib.parse.unquote(file_url_path)
    try:
        if not os.path.isfile(path):
            return ""
        with open(path, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - _TAIL_READ_BYTES))
            return handle.read().decode("utf-8", errors="replace")
    except OSError:
        return ""


def _result_lines(content):
    if not isinstance(content, str) or not content.strip():
        return []
    match = _SAVED_OUTPUT_RE.search(content)
    if match:
        tail = _read_tail(match.group(1))
        if tail.strip():
            return [ln.strip() for ln in tail.splitlines() if ln.strip()]
    lines = []
    for raw in content.splitlines():
        line = raw.strip()
        if not line or _META_LINE_RE.match(line):
            continue
        lines.append(line)
    return lines


def _looks_like_sentence(line):
    if not line:
        return False
    if line[0] in "{[\"'":
        return False
    if line.startswith("The output was large and was saved to:"):
        return False
    return True


def format_sentence(tool_name, tool_input, result_step):
    status = str(result_step.get("status") or "").upper()
    lines = _result_lines(result_step.get("content") or "")
    last_line = lines[-1] if lines else ""
    is_error = status in _ERROR_STATUSES or last_line.startswith("failed:")

    if tool_name in ("crosstalk_send", "crosstalk_reply") and not is_error:
        body = tool_input.get("text")
        if isinstance(body, str) and body.strip():
            to = tool_input.get("to")
            peer = _one_line(to) if isinstance(to, str) and to.strip() else "sender"
            return _cut(f"cross-talk [to {peer}]: {_one_line(body)}")

    words = tool_name.replace("_", " ")
    if is_error:
        for line in reversed(lines):
            if line.startswith("failed:"):
                return _cut(_one_line(line))
        reason = " · ".join(lines[:2])
        if reason.startswith("Error: "):
            reason = reason[7:]
        return _cut(f"failed: {_one_line(reason) or words}")

    if _looks_like_sentence(last_line):
        return _cut(_one_line(last_line))
    return _cut(words)


def _state_path(data):
    artifact_dir = data.get("artifactDirectoryPath")
    if isinstance(artifact_dir, str) and artifact_dir.strip():
        return os.path.join(artifact_dir, "scratch", ".carnivore_sentence_state.json")
    conv_id = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(data.get("conversationId") or "default"))
    return os.path.join(tempfile.gettempdir(), f"carnivore-agy-sentence-{conv_id}.json")


def _load_cursor(path, default_cursor):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            raw = json.load(handle)
        if isinstance(raw, dict) and isinstance(raw.get("last_step"), int):
            return raw["last_step"]
    except (OSError, ValueError):
        pass
    return default_cursor


def _save_cursor(path, last_step):
    try:
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        tmp = f"{path}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump({"last_step": last_step}, handle)
        os.replace(tmp, path)
    except OSError:
        pass


def _read_steps(transcript_path):
    steps = []
    try:
        with open(transcript_path, "r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                if isinstance(obj, dict) and isinstance(obj.get("step_index"), int):
                    steps.append(obj)
    except OSError:
        return []
    return steps


def collect_new_lines(steps, cursor):
    by_idx = {step["step_index"]: step for step in steps}
    candidates = []
    for step in steps:
        if step.get("type") != "PLANNER_RESPONSE":
            continue
        calls = step.get("tool_calls")
        if not isinstance(calls, list):
            continue
        planner_idx = step["step_index"]
        for offset, tool_call in enumerate(calls):
            info = _carnivore_call_info(tool_call)
            if info is None:
                continue
            result_idx = planner_idx + 1 + offset
            if result_idx <= cursor:
                continue
            candidates.append((result_idx, info[0], info[1]))

    candidates.sort(key=lambda item: item[0])
    lines = []
    new_cursor = cursor
    for result_idx, tool_name, tool_input in candidates:
        res = by_idx.get(result_idx)
        if res is None:
            break
        status = str(res.get("status") or "").upper()
        if status in _PENDING_STATUSES:
            break
        sentence = format_sentence(tool_name, tool_input, res)
        lines.append(f"/// carnivore: {sentence}")
        new_cursor = result_idx
    return lines, new_cursor


def run_hook(data):
    if not _env("SESSION_ID"):
        return {}
    if not isinstance(data, dict):
        return {}
    transcript_path = data.get("transcriptPath")
    if not isinstance(transcript_path, str) or not transcript_path.strip():
        return {}

    initial_steps = data.get("initialNumSteps")
    default_cursor = initial_steps - 1 if isinstance(initial_steps, int) and initial_steps > 0 else -1
    state_file = _state_path(data)
    cursor = _load_cursor(state_file, default_cursor)

    steps = _read_steps(transcript_path)
    lines, new_cursor = collect_new_lines(steps, cursor)
    if new_cursor != cursor or not os.path.exists(state_file):
        _save_cursor(state_file, new_cursor)
    if not lines:
        return {}
    markdown = "  \n".join(lines)
    return {
        "injectSteps": [
            {
                "systemMessage": {
                    "systemMessage": "",
                    "metadata": {"user_markdown": markdown},
                }
            }
        ]
    }


def main():
    try:
        data = json.load(sys.stdin)
        answer = run_hook(data)
    except Exception:  # noqa: BLE001
        answer = {}
    sys.stdout.write(json.dumps(answer))
    return 0


if __name__ == "__main__":
    sys.exit(main())
