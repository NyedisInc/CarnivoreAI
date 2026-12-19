#!/usr/bin/env python3

import json
import os
import re
import sys

MAX_LEN = 140
_CARNIVORE_MCP_RE = re.compile(r"^mcp__[\w-]*carnivore[\w-]*?__(.+)$", re.IGNORECASE)
_CARNIVORE_APPS_RE = re.compile(r"^mcp__codex_apps__carnivore[_.-](.+)$", re.IGNORECASE)


def _env(name):
    return os.environ.get("CARNIVORE_" + name) or os.environ.get("CLOUDECODE_" + name) or ""


def _one_line(text):
    return " ".join(str(text).split()).strip()


def _cut(text, limit=MAX_LEN):
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 3)].rstrip() + "..."


def _short_tool_name(tool_name):
    if not isinstance(tool_name, str):
        return None
    for pattern in (_CARNIVORE_MCP_RE, _CARNIVORE_APPS_RE):
        match = pattern.match(tool_name)
        if match:
            return match.group(1)
    return None


def _parse_input(raw_input):
    if isinstance(raw_input, dict):
        return raw_input
    if isinstance(raw_input, str) and raw_input.strip():
        try:
            parsed = json.loads(raw_input)
            if isinstance(parsed, dict):
                return parsed
        except ValueError:
            pass
    return {}


def _unwrap_response(raw_response):
    resp = raw_response
    if isinstance(resp, str):
        stripped = resp.strip()
        if stripped.startswith(("{", "[")):
            try:
                resp = json.loads(stripped)
            except ValueError:
                return [{"type": "text", "text": resp}], False, ""
        else:
            return [{"type": "text", "text": resp}], False, ""

    if isinstance(resp, list):
        return [b for b in resp if isinstance(b, dict)], False, ""

    if isinstance(resp, dict):
        if "Err" in resp and len(resp) == 1:
            err_val = resp["Err"]
            err_text = err_val if isinstance(err_val, str) else json.dumps(err_val)
            return [{"type": "text", "text": err_text}], True, err_text
        if "Ok" in resp and len(resp) == 1:
            return _unwrap_response(resp["Ok"])
        is_error = bool(resp.get("isError") or resp.get("is_error") or resp.get("error"))
        err_msg = resp.get("error") if isinstance(resp.get("error"), str) else ""
        content = resp.get("content")
        if isinstance(content, list):
            return [b for b in content if isinstance(b, dict)], is_error, err_msg
        if isinstance(content, str):
            return [{"type": "text", "text": content}], is_error, err_msg
        text = resp.get("text")
        if isinstance(text, str):
            return [{"type": "text", "text": text}], is_error, err_msg
        return [], is_error, err_msg

    return [], False, ""


def _text_blocks(blocks):
    out = []
    for block in blocks:
        if block.get("type", "text") == "text" and isinstance(block.get("text"), str):
            out.append(block)
    return out


def _looks_like_sentence(line):
    if not line:
        return False
    return line[0] not in "{[\""


def _extract_sentence(blocks):
    texts = _text_blocks(blocks)
    for block in texts:
        meta = block.get("_meta")
        if isinstance(meta, dict) and meta.get("carnivore_sentence") is True:
            return _one_line(block["text"])
    if len(texts) >= 2:
        return _one_line(texts[-1]["text"])
    if len(texts) == 1:
        lines = [ln.strip() for ln in texts[0]["text"].splitlines() if ln.strip()]
        if len(lines) >= 2 and _looks_like_sentence(lines[-1]):
            return _one_line(lines[-1])
        if len(lines) == 1 and lines[0].startswith("failed:"):
            return _one_line(lines[0])
    return ""


def _extract_error_reason(blocks, fallback_err):
    texts = _text_blocks(blocks)
    all_lines = []
    for block in texts:
        for raw in block["text"].splitlines():
            stripped = raw.strip()
            if stripped:
                all_lines.append(stripped)
    for line in reversed(all_lines):
        if line.startswith("failed:"):
            return _one_line(line)
    if fallback_err:
        return f"failed: {_one_line(fallback_err)}"
    reason = " · ".join(all_lines[:2])
    if reason.startswith("Error: "):
        reason = reason[7:]
    return f"failed: {_one_line(reason)}" if reason else ""


def format_sentence(short_name, tool_input, raw_response):
    blocks, is_error, fallback_err = _unwrap_response(raw_response)
    extracted = _extract_sentence(blocks)
    if extracted.startswith("failed:"):
        is_error = True

    if short_name in ("crosstalk_send", "crosstalk_reply") and not is_error:
        body = tool_input.get("text")
        if isinstance(body, str) and body.strip():
            to = tool_input.get("to")
            peer = _one_line(to) if isinstance(to, str) and to.strip() else "sender"
            return _cut(f"cross-talk [to {peer}]: {_one_line(body)}")

    words = short_name.replace("_", " ")
    if is_error:
        err = _extract_error_reason(blocks, fallback_err)
        return _cut(err or f"failed: {words}")

    return _cut(extracted or words)


def run_hook(data):
    if not _env("SESSION_ID"):
        return {}
    if not isinstance(data, dict):
        return {}
    short_name = _short_tool_name(data.get("tool_name"))
    if not short_name:
        return {}
    tool_input = _parse_input(data.get("tool_input"))
    sentence = format_sentence(short_name, tool_input, data.get("tool_response"))
    return {"systemMessage": f"/// carnivore: {sentence}"}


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
