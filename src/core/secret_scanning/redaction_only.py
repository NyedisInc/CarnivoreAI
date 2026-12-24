
from __future__ import annotations

import re
from typing import Callable, Match, Optional, Pattern, Tuple

from src.core.message_model_secret_guards import has_mixed_alphabet

DETECTOR_PROVIDER_API_KEY: str = "provider_api_key"
DETECTOR_TELEGRAM_BOT_TOKEN: str = "telegram_bot_token"
DETECTOR_GOOGLE_OAUTH_TOKEN: str = "google_oauth_token"
DETECTOR_PASSWORD_FIELD: str = "password_field"
DETECTOR_BASIC_AUTH: str = "basic_auth"
DETECTOR_COOKIE_HEADER: str = "cookie_header"
DETECTOR_COMMAND_PASSWORD: str = "command_password"

_CODE_WORDS = frozenset((
    "str", "string", "int", "bool", "bytes", "any", "none", "null", "nil",
    "undefined", "true", "false", "optional", "secretstr", "password",
    "passwd", "passphrase",
))

_DOTTED_NAME_RE = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+")
_NAME_RE = re.compile(r"[A-Za-z_]+")
_PASSWORD_NAMES = ("password", "passwd", "passphrase")
_CONTINUATION_RE = re.compile(r"\\[ \t]*\r?\n")


def _reads_as_password(match: Match[str]) -> bool:
    value = match.group("value")
    lowered = value.lower()
    if "untrusted".startswith(lowered) or value.startswith(("&", "----")):
        return False
    if lowered in _CODE_WORDS or value.endswith(":"):
        return False
    if _DOTTED_NAME_RE.fullmatch(value):
        return False
    return not (_NAME_RE.fullmatch(value) and any(name in lowered for name in _PASSWORD_NAMES))


def _mixed_value(match: Match[str]) -> bool:
    return has_mixed_alphabet(match.group("value"))


_PROVIDER_KEY_RE = re.compile(
    r"(?P<value>sk-or-v1-[A-Za-z0-9_\-]{16,}|xai-[A-Za-z0-9]{24,}"
    r"|gsk_[A-Za-z0-9]{32,}|pplx-[A-Za-z0-9]{32,}|nvapi-[A-Za-z0-9_\-]{40,}"
    r"|do[opr]_v1_[A-Za-z0-9]{32,}|AGE-SECRET-KEY-(?:PQ-)?1[0-9A-Z]{20,})"
)

_RT_TOKEN_RE = re.compile(
    r"(?P<value>(?P<name>rt_)(?:(?<![A-Za-z0-9_.\-]rt_)|(?<=\\[bfnrt]rt_))[A-Za-z0-9_.\-]{30,})"
)

_TELEGRAM_RE = re.compile(
    r"(?<![0-9])[0-9]{6,12}:(?P<value>(?=[A-Za-z0-9_\-]{0,34}[A-Z])(?=[A-Za-z0-9_\-]{0,34}[a-z])[A-Za-z0-9_\-]{35,64})"
)

_GOOGLE_OAUTH_RE = re.compile(
    r"(?P<value>ya29\.[A-Za-z0-9_\-]{30,}|(?<![A-Za-z0-9.:_\-])1//0[A-Za-z0-9_\-]{30,})"
)

_PASSWORD_COLON_RE = re.compile(
    r"""(?P<name>[Pp](?i:assword|asswd|assphrase))["']?[ \t]*:[ \t]*["']?"""
    r"""(?P<value>(?![$<{*\[/~.:]|op://)"""
    r"""(?:[^\s"'`,;<>{}()\[\]|Pp]|[Pp](?!(?i:assword|asswd|assphrase)["']?[ \t]*:)){4,}(?<!\\))"""
)

_PASSWORD_JSON_RE = re.compile(
    r"""[Pp](?i:assword|asswd|assphrase)["'][ \t]*:[ \t]*"(?P<value>(?![$<{*]|op://)(?:[^"\\\r\n]|\\.){4,512})\""""
)

_BASIC_AUTH_RE = re.compile(
    r"""[Aa](?i:uthorization)["']?[ \t]*[:=][ \t]*["']?(?i:basic)[ \t]+(?P<value>[A-Za-z0-9+/_\-]{8,}={0,2})"""
)

_COOKIE_NAME = r"[!#$%&*+\-.^_|~0-9A-Za-z\[\]]+"
_COOKIE_VALUE = r"""(?:"[^"\r\n;]*"|(?:[^\s"';]|'(?=\w))+(?:[ \t](?:[^"';\r\n]|'(?=\w)){0,256}(?=;))?)"""

_COOKIE_RE = re.compile(
    r"""[Cc](?i:ookie)["']?[ \t]*:[ \t]*["']?"""
    + _COOKIE_NAME + r"=(?P<value>(?:" + _COOKIE_VALUE + r"|(?=;[; \t]*" + _COOKIE_NAME + r"))"
    + r"(?:;[; \t]*" + _COOKIE_NAME + r"(?:=" + _COOKIE_VALUE + r"?)?)*(?<!\\))"
)

_CURL_USER_RE = re.compile(
    r"(?P<name>-(?<=\s-)(?:[A-Za-z]{0,8}[uU]|-(?:proxy-)?user))[ \t=]*[\"']?"
    r"[^\s:\"'$]{1,128}:(?P<value>(?![$<{*])[^\s\"']{2,}(?<!\\))"
)
_MYSQL_RE = re.compile(r"(?P<name>-p(?<=\s-p))[\"']?(?P<value>(?![$<{*])[^\s\"']{3,}(?<!\\))")


_NEXT_COMMAND = ("; ", " && ", " | ", " || ")


def _on_command_line(*commands: str, same_command: bool = False) -> Callable[[Match[str]], bool]:
    def accept(match: Match[str]) -> bool:
        head = _CONTINUATION_RE.sub(" ", match.string[max(0, match.start() - 512):match.start()])
        line = head[head.rfind("\n") + 1:]
        if same_command:
            line = line[max(line.rfind(mark) for mark in _NEXT_COMMAND) + 1:]
        return any(command in line for command in commands)
    return accept


_PROSE_WORDS = _CODE_WORDS | frozenset((
    "text", "value", "option", "options", "flag", "flags", "argument", "arguments", "parameter", "switch", "instead", "with", "from",
    "when", "that", "this", "then", "will", "must", "should", "takes", "requires", "required", "prompt", "file", "stdin", "only", "also",
    "because", "which", "here", "there", "into", "over", "does", "makes", "lets", "sets", "reads", "asks",
))


def _is_argument(match: Match[str]) -> bool:
    lowered = match.group("value").strip(".,:;)").lower()
    if lowered in _PROSE_WORDS or (_NAME_RE.fullmatch(lowered) and any(name in lowered for name in _PASSWORD_NAMES)):
        return False
    return _FLAG_HEAD_RE.search(match.string[max(0, match.start() - 60):match.start()]) is not None


def _argument(least: int) -> str:
    return (
        r"""(?:\$(?='))?(?P<quote>\\?["'])?(?P<value>(?(quote)(?!\$\{?\w+\}?\\?")(?:(?!(?P=quote))[^\r\n]){%d,}|(?![$<{*\[(\-])[^\s"']{%d,})(?<!\\))""" % (least, least)
    )


_PASSWORD_FLAG_RE = re.compile(r"(?P<name>[Pp](?<=-[Pp])(?i:ass(?:word|wd|phrase)?))(?:[ \t]+|=)" + _argument(4))
_FLAG_HEAD_RE = re.compile(r"(?<![\w\-])--?(?:[A-Za-z0-9]{1,24}-){0,2}\Z")
_SSHPASS_RE = re.compile(
    r"(?:sshpass[ \t]+(?:-[A-Za-oq-z]\S{0,64}[ \t]+){0,4}-p[ \t]*|(?:SSHPASS|REDISCLI_AUTH|MYSQL_PWD)=)" + _argument(2)
)
_REDIS_RE = re.compile(r"(?P<name>-a(?<=\s-a))[ \t]+" + _argument(3))
_REGISTRY_LOGIN_RE = re.compile(r"(?P<name>-p(?<=\s-p))(?:[ \t]+|=)" + _argument(3))
_AWS_CONFIGURE_RE = re.compile(
    r"(?P<name>aws_(?:secret_access_key|session_token))[ \t]+(?:--[a-z\-]{2,32}(?:[ \t]+|=)[^\s\"']{1,64}[ \t]+){0,2}" + _argument(16)
)


_NETRC_RE = re.compile(
    r"machine(?<![A-Za-z0-9_]machine)[ \t\r\n]{1,16}[^\s]{1,256}[ \t\r\n]{1,16}login[ \t\r\n]{1,16}[^\s]{1,256}"
    r"[ \t\r\n]{1,16}password[ \t\r\n]{1,16}(?P<value>[^\s\"]{1,256}(?<!\\))"
)

PATTERNS: Tuple[Tuple[str, Pattern[str], Optional[Callable[[Match[str]], bool]], bool], ...] = (
    (DETECTOR_COOKIE_HEADER, _COOKIE_RE, None, False),
    (DETECTOR_BASIC_AUTH, _BASIC_AUTH_RE, None, False),
    (DETECTOR_PASSWORD_FIELD, _PASSWORD_JSON_RE, None, True),
    (DETECTOR_PASSWORD_FIELD, _PASSWORD_COLON_RE, _reads_as_password, True),
    (DETECTOR_COMMAND_PASSWORD, _CURL_USER_RE, _on_command_line("curl"), True),
    (DETECTOR_COMMAND_PASSWORD, _MYSQL_RE, _on_command_line("mysql", "mariadb"), True),
    (DETECTOR_COMMAND_PASSWORD, _NETRC_RE, None, True),
    (DETECTOR_COMMAND_PASSWORD, _PASSWORD_FLAG_RE, _is_argument, True),
    (DETECTOR_COMMAND_PASSWORD, _SSHPASS_RE, None, True),
    (DETECTOR_COMMAND_PASSWORD, _REDIS_RE, _on_command_line("redis-cli", "valkey-cli", same_command=True), True),
    (DETECTOR_COMMAND_PASSWORD, _REGISTRY_LOGIN_RE,
     _on_command_line("docker login", "podman login", "registry login", "oras login", same_command=True), True),
    (DETECTOR_COMMAND_PASSWORD, _AWS_CONFIGURE_RE, _on_command_line("configure"), True),
    (DETECTOR_PROVIDER_API_KEY, _PROVIDER_KEY_RE, None, False),
    (DETECTOR_PROVIDER_API_KEY, _RT_TOKEN_RE, _mixed_value, False),
    (DETECTOR_TELEGRAM_BOT_TOKEN, _TELEGRAM_RE, None, False),
    (DETECTOR_GOOGLE_OAUTH_TOKEN, _GOOGLE_OAUTH_RE, None, False),
)

COMMAND_HINTS: Tuple[str, ...] = (
    "curl", "mysql", "mariadb", "-pass", "sshpass", "redis-cli", "rediscli_auth", "valkey-cli",
    "login", "aws_se",
)

NAMES: Tuple[str, ...] = tuple(dict.fromkeys(row[0] for row in PATTERNS))
