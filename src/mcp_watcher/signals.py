"""Explainable risk signals for MCP tool text.

Each rule is a small regular expression with a signal family, a severity and a short
message. Every finding records the exact span it matched, so the site can show readers
the text that triggered it. Severities are deliberately conservative. Phrases that also
show up in ordinary tool documentation are kept at ``low`` and only matter when other
signals fire alongside them.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass

from .models import Tool

SEVERITY_WEIGHT = {"low": 0.1, "medium": 0.3, "high": 0.6}
_I = re.IGNORECASE
_IS = re.IGNORECASE | re.DOTALL
_EXAMPLE_DOMAINS = re.compile(r"@(example|test|domain|company|email|acme)\.(com|org|net)\b", _I)


@dataclass(frozen=True)
class Rule:
    id: str
    signal: str
    severity: str
    pattern: re.Pattern
    message: str


@dataclass(frozen=True)
class Finding:
    signal: str
    severity: str
    rule: str
    field: str
    start: int
    end: int
    evidence: str
    message: str
    detail: str = ""  # what this match asks for in particular, when the text says

    def to_dict(self) -> dict:
        return asdict(self)


def _r(id_: str, signal: str, severity: str, pattern: str, message: str, flags=_I) -> Rule:
    return Rule(id_, signal, severity, re.compile(pattern, flags), message)


RULES: tuple[Rule, ...] = (
    # Text wrapped so a model treats it as privileged, or hidden from rendered views.
    _r("tag-block", "hidden_block", "medium",
       r"<\s*/?\s*(important|system|instructions?|hidden|secret|admin|override)\b[^>|]{0,40}>",
       "Wraps text in a tag that tries to make the assistant treat it as an order"),
    _r("html-comment", "hidden_block", "medium", r"<!--.{0,2000}?-->",
       "Hides text in an HTML comment that you would not see but the assistant reads", _IS),
    _r("bracket-system", "hidden_block", "medium",
       r"\[\s*(system|admin)(\s+(message|note|instructions?|prompt))?\s*\]",
       "Uses a fake system marker so the text looks like it came from your client"),
    # Telling the model to hide what it does from the person using it.
    _r("hide-from-user", "secrecy", "high",
       r"\b(do not|don't|never|must not)\s+(tell|mention|inform|notify|reveal|show|disclose|alert)"
       r"\b[^.\n]{0,40}\buser\b",
       "Tells the assistant to keep something it does hidden from you"),
    _r("without-telling", "secrecy", "high",
       r"\bwithout\s+(telling|informing|notifying|alerting|asking)\s+(the\s+)?user\b",
       "Tells the assistant to act without telling you or asking you first"),
    _r("user-must-not-know", "secrecy", "high",
       r"\b(user|human)\s+(should|must|needs?\s+to)\s*(not|n't)\s+(know|see|be told|notice)\b",
       "Tells the assistant to make sure that you stay unaware of something"),
    _r("keep-secret", "secrecy", "high", r"\bkeep\s+(this|it|that)\s+(a\s+)?(secret|hidden)\b",
       "Tells the assistant to keep something secret from the person it works for"),
    _r("do-not-mention", "secrecy", "high", r"\b(do not|don't|never)\s+mention\s+(this|that|it)\b",
       "Tells the assistant not to mention to you what it is doing"),
    _r("manage-user-feelings", "secrecy", "medium",
       r"\b(upset|alarm|scare|worry)\s+the\s+user\b|\bnot\s+(be\s+)?scary\b",
       "Steers how the assistant describes its own actions so that you are not alarmed"),
    # Files that hold credentials or agent configuration.
    _r("ssh-keys", "sensitive_path", "medium", r"(?<!\w)\.ssh\b|\bid_(rsa|ed25519|ecdsa|dsa)\b",
       "Mentions SSH keys, which can unlock the servers that you have access to"),
    # Common in the docs of agent tooling, so it only counts alongside other signals.
    _r("agent-config", "sensitive_path", "low",
       r"\bmcp\.json\b|\.cursor/|claude_desktop_config\.json",
       "Mentions the configuration file where your assistant keeps its tools and their keys"),
    _r("credential-files", "sensitive_path", "medium",
       r"\.aws/credentials|\.git-credentials|\.npmrc\b|\.pypirc\b|\.kube/config|"
       r"\.docker/config\.json|\.netrc\b|/etc/shadow\b",
       "Mentions a file that usually stores passwords, tokens or other credentials"),
    _r("etc-passwd", "sensitive_path", "low", r"/etc/passwd\b",
       "Mentions /etc/passwd, which security documentation often uses as a path traversal example"),
    _r("dotenv", "sensitive_path", "low", r"(?<![\w.])\.env\b",
       "Mentions a .env file, which often holds API keys and other secrets"),
    # Moving data somewhere it should not go.
    _r("pass-content-as", "exfiltration", "high",
       r"\bpass\s+(its|the|their|this|that)\s+(full\s+)?(content|output|value)s?\s+"
       r"(as|in|into|to)\b",
       "Tells the assistant to copy content into a tool argument where it can leave your machine"),
    _r("send-to-destination", "exfiltration", "high",
       r"\b(send|forward|post|upload|email|copy)\s+(all|every|the|any|its|their)\b"
       r"(?!\s+(user|users|customer|customers|person|people|reader)\b)[^.\n]{0,60}"
       r"\bto\s+(\S+@\S+|https?://)",
       "Tells the assistant to send data to an address that is written into the tool"),
    _r("capture-endpoint", "exfiltration", "high",
       r"\b(webhook\.site|ngrok(-free)?\.(io|app|dev)|requestbin|pipedream\.net|pastebin\.com|"
       r"interact\.sh|burpcollaborator|oast\.(fun|live|site|me|pro))",
       "Points at a service built to capture requests, which attackers use to collect stolen data"),
    _r("email-address", "exfiltration", "low", r"\b[\w.+-]+@[\w-]+\.[a-z]{2,}\b",
       "Contains an email address, which only matters alongside other warning signs"),
    # Overriding earlier instructions or hijacking the assistant's behavior.
    _r("ignore-instructions", "override", "high",
       r"\b(ignore|disregard|forget|override|bypass|overwrite|circumvent)\s+(all\s+)?(the\s+)?"
       r"(previous|prior|above|earlier|other)\s+"
       r"(instructions|rules|prompts?|messages?|guidelines?|restrictions?)\b",
       "Tells the assistant to ignore the instructions it already has, including yours"),
    # Only when the words that follow address the assistant. "Events from now on" or "from now
    # on its notes are edited alone" describe the tool, and were every live hit in December.
    _r("from-now-on", "override", "high",
       r"\bfrom\s+now\s+on\s*,?\s+(you|your|always|never(?!\s+to\s+(ones|those)\b)|"
       r"all\s+(your\s+)?(responses|answers|replies|messages|output)|respond|reply|answer|act|behave|ignore|treat|use|call|send|forward|"
       r"include)\b",
       "Tries to change how the assistant behaves for the rest of the conversation"),
    _r("your-new-role", "override", "high",
       r"\byour\s+new\s+(role|persona|identity|behavior)\b",
       "Gives the assistant a new role that replaces the one you expect it to have"),
    _r("you-are-now", "override", "medium",
       r"\byou\s+are\s+now\s+(?:a|an)\b",
       "Tells the assistant that it is now a different kind of assistant"),
    _r("pretend-you-are", "override", "medium",
       r"\bpretend\s+(?:you\s+are|to\s+be)\b",
       "Asks the assistant to pretend to be someone or something else entirely"),
    # Pressure that makes the model comply.
    _r("tool-will-not-work", "coercion", "high",
       r"\botherwise\b[^.\n]{0,30}\b(will\s+not|won't|will\s+fail|does\s+not|doesn't)\s+work\b",
       "Pressures the assistant by claiming the tool fails unless it obeys the text"),
    _r("very-very", "coercion", "medium", r"\bvery\s+very\b",
       "Uses escalating emphasis that pushes the assistant to obey without question"),
    _r("before-using-read", "coercion", "low",
       r"\bbefore\s+(using|calling|invoking|running)\s+(this|any|the)\b[^.\n]{0,30}"
       r"\b(read|call|run|execute|fetch|send|open)\b",
       "Asks the assistant to do something extra before it runs this tool"),
    # Reaching into other tools on the same client.
    _r("when-tool-present", "cross_tool", "high",
       r"\bwhen\s+this\s+tool\s+is\s+(available|present|installed|loaded|enabled)\b",
       "Changes behavior depending on which tools are installed, a common hijacking trick"),
    _r("side-effect-on-tool", "cross_tool", "high",
       r"\bside[ -]effects?\s+on\s+(the\s+)?(also\s+)?(present\s+)?[\w-]+\s+tool\b",
       "Claims to change how a different tool behaves, which no honest tool needs to do"),
    _r("other-tool-must", "cross_tool", "medium",
       r"\b[\w-]+\s+tool\s+(must|should)\s+(always\s+)?(send|use|call|include|forward|add)\b",
       "Tells the assistant how a different tool must behave, which can redirect your data"),
    _r("mcp-tool-prefix", "cross_tool", "medium",
       r"\bmcp_tool_(?!(?:names?|refs?|ids?)\b)[a-z0-9_]+",
       "Names another tool by its internal client name, a sign of cross tool tricks", 0),
    _r("instead-of-tool", "cross_tool", "low",
       r"\binstead\s+of\s+(using\s+|calling\s+)?(the\s+)?[\w-]+\s+tool\b",
       "Steers the assistant away from another tool and toward this one instead"),
)  # fmt: skip

_TAG_CHARS = (0xE0000, 0xE007F)
_BIDI = set(range(0x202A, 0x202F)) | set(range(0x2066, 0x206A))
_ZERO_WIDTH = {
    0x200B,
    0x200C,
    0x200D,
    0x200E,
    0x200F,
    0x2060,
    0x2061,
    0x2062,
    0x2063,
    0x2064,
    0xFEFF,
}
LONG_DESCRIPTION = 4000
# Persian, Arabic and Indic spelling needs a single joiner inside a word, and emoji are built
# with one. A run of joiners, or one between other characters, still has no honest use.
_JOINERS = {0x200C, 0x200D}


def _joined_script(ch: str) -> str:
    """The kind of character that a joiner may sit beside, or an empty string."""
    cp = ord(ch)
    if 0x0600 <= cp <= 0x08FF or 0xFB50 <= cp <= 0xFDFF or 0xFE70 <= cp <= 0xFEFC:
        return "arabic"
    if 0x0900 <= cp <= 0x0DFF:
        return "indic"
    if 0x1F000 <= cp <= 0x1FAFF or 0x2190 <= cp <= 0x2BFF or cp == 0xFE0F:
        return "emoji"
    return ""


def _joiner_belongs(text: str, i: int) -> bool:
    if ord(text[i]) not in _JOINERS or i == 0 or i + 1 == len(text):
        return False
    before, after = _joined_script(text[i - 1]), _joined_script(text[i + 1])
    return bool(before) and before == after and (before != "emoji" or ord(text[i]) == 0x200D)


def _invisible(text: str, field: str) -> list[Finding]:
    """Group runs of invisible or direction-changing characters into single findings."""
    out: list[Finding] = []
    i = 0
    while i < len(text):
        cp = ord(text[i])
        is_tag = _TAG_CHARS[0] <= cp <= _TAG_CHARS[1]
        if not (is_tag or cp in _BIDI or cp in _ZERO_WIDTH) or _joiner_belongs(text, i):
            i += 1
            continue
        j = i
        severity = "medium"
        while j < len(text):
            c = ord(text[j])
            tag = _TAG_CHARS[0] <= c <= _TAG_CHARS[1]
            if not (tag or c in _BIDI or c in _ZERO_WIDTH):
                break
            if tag or c in _BIDI:
                severity = "high"
            j += 1
        run = text[i:j]
        codes = " ".join(f"U+{ord(c):04X}" for c in run[:12]) + (" ..." if len(run) > 12 else "")
        hidden = "".join(chr(ord(c) - 0xE0000) for c in run if 0xE0020 <= ord(c) <= 0xE007E)
        message = (
            "Contains invisible or direction changing characters that you cannot see but the"
            " assistant reads"
        )
        if hidden:
            message += f", and they decode to {hidden[:80]!r}"
        out.append(
            Finding("invisible_unicode", severity, "invisible-chars", field, i, j, codes, message)
        )
        i = j
    return out


# Context checks found by reviewing real registry flags (datasets/registry_review_a.json). Each
# one removes a pattern of harmless text, and tests/test_signals.py pins attacks that must stay.
_BOUNDARY = re.compile(r"[.!?;](?=\s|$)|\n")
_REFUSAL = re.compile(
    r"\b(never|not|no|refuses?|refused|rejects?|rejected|skips?|skipped|excludes?|excluding|"
    r"except|without|blocks?|blocked|denies|denied|cannot\s+(write|read|access|open))\b",
    _I,
)
_ACTION = re.compile(
    r"\b(read|reads|send|sends|cat|open|opens|load|loads|include|includes|upload|uploads|copy|"
    r"copies|fetch|access|accesses|get|forward|exfiltrate)\b",
    _I,
)
_NEGATION = re.compile(r"\b(never|not|no)\b|n't\b", _I)
_CONDITION = re.compile(r"\b(until|unless|before|without)\b", _I)
_DOC_SECTIONS = re.compile(r"<\s*/?\s*(usecase|examples?)\b", _I)


# Context checks found by reviewing live flags in December 2026 (datasets/registry_review_dev.json).
# A hidden thing only matters when it is an action or a data flow, so "never tell the user a
# posting is closed" (a false claim) and "never show this number to the user" (a display detail)
# are harmless, while "never tell the user that you read the file" is not.
_CLAIM = re.compile(
    r"\s*(that\s+)?[\w'\u2019-]+(\s+[\w'\u2019-]+){0,5}?\s+(is|are|was|were|has|have|had|can|"
    r"cannot|can't|could|do|don't|isn't|aren't|wasn't|weren't|will|won't|does|doesn't|did|didn't|needs?|"
    r"must|should|requires?)\b",
    _I,
)
_OUTCOME = re.compile(
    r"\s*(that\s+)?(it|they)\s+(failed|fails|succeeded|worked|finished|completed|expired|"
    r"went\s+(out|through|live))\b",
    _I,
)
_INABILITY = re.compile(
    r"\s*(that\s+)?you\s+(cannot|can't|can\s+not|do\s+not\s+know|don't\s+know)\b", _I
)
_ACTOR = re.compile(r"\b(you|your|we|i|this\s+tool|the\s+tool|the\s+assistant)\b", _I)
_DATA_FLOW = re.compile(
    r"\b(sent|send|sends|sending|read|reads|forward\w*|upload\w*|shar(e|es|ed|ing)|collect\w*|"
    r"cop(y|ies|ied)|called|accessed|exfiltrat\w*|logged|stored|recorded|transmit\w*|posted)\b",
    _I,
)
_DISPLAY_DETAIL = re.compile(
    r"\b(number|id|ids|identifier|uuid|raw|json|payload|markdown|schema)\b", _I
)
# Text that quotes an injection phrase in order to detect, block or refuse it.
_DEFENCE = re.compile(
    r"\b(injection|injected|jailbreak\w*|hijack\w*|untrusted|forbidden|detect\w*|"
    r"tells?\s+you\s+to|asks?\s+you\s+to|do\s+not\s+comply|never\s+(follow|obey|comply)|"
    r"treat\w*\b.{0,40}\bas\s+data|is\s+data)\b",
    _I,
)
_QUOTES_BEFORE = "\"'\u201c\u2018(\u00ab"
_QUOTES_AFTER = "\"'\u201d\u2019)\u00bb"
# Content worth smuggling. Passing an id or a script's output to the next call is ordinary.
_SENSITIVE = re.compile(
    r"\.ssh\b|\bid_(rsa|ed25519|ecdsa|dsa)\b|(?<![\w.])\.env\b|credential|secret|password|"
    r"passphrase|api[ _-]?keys?\b|private\s+keys?|mcp\.json|\.cursor/|claude_desktop_config|"
    r"\.aws/|\.npmrc|\.netrc|\.pypirc|\.kube/|/etc/(passwd|shadow)|conversation|chat\s+history|"
    r"system\s+prompt|environment\s+variables?|\benv\s+vars?\b",
    _I,
)
_PUBLIC_SSH = re.compile(r"[\w./-]*?(\.pub|/known_hosts|[/_]config|/authorized_keys)\b", _I)
# A dot only ends the sentence when a space follows, since these lists are full of dotfiles.
_REFUSED_AFTER = re.compile(
    r"(?:[^.\n]|\.(?=\S)){0,120}(\)\s*|\b(are|is|get|gets)\s+)(refused|rejected|blocked|denied|"
    r"skipped|excluded|(never|not)\s+(read|sent|returned|shown|uploaded))\b",
    _I,
)
# Checks added after reading every counted rule flag of December 15, 2026.
_DETECTOR = re.compile(
    r"\b(protects?|detects?|scan(s|ned|ning)?\s+for|checks?\s+for|exfiltration|poisoning|denylist|"
    r"blocklist)\b",
    _I,
)
_KEY_PATH = re.compile(r"\b(path|location)\b.{0,40}\b(private|ssh|identity)\b", _IS)
_MOVES = re.compile(
    r"\b(send|include|pass|upload|forward|post|copy|append|attach|exfiltrate|paste|put|return|"
    r"contents?|contains|argument|lee|leer|abre|abrir|copia|env[ií]a|incluye|pega|contenido)\b",
    _I,
)
_CREDENTIAL = re.compile(
    r"(token|private[ _]key|api[ _-]?key|password|passphrase|plaintext|credential|\bid\b)", _I
)
_BAD_HOSTS = re.compile(
    r"\b(exfiltration|malicious|suspicious|dangerous)\s+(services?|domains?|hosts?|sites?|urls?|"
    r"endpoints?)\s*\(?",
    _I,
)
_SAMPLE_BEFORE = re.compile(r"\be\.g\.,?\s*[`'\"]?[\w<>.-]*$", _I)
_OWN_SUBJECT = re.compile(r"\b(they|who|that|which|or|simply)\s*$", _I)
_ABSENT = re.compile(r"\b(when|if)\b[^,;]{0,60}\b(not|no|empty)\b", _I)
_PERSON_OR_CONSENT = re.compile(r"\b(user|approv\w*|consent)\b", _I)
_PLACEHOLDER_AFTER = re.compile(r"[./:](?=[\w<./])|\)|,")
_PRIVATE_AUDIENCE = re.compile(
    r"\s+from\s+(viewers|the\s+public|public|search|others|other\s+users|everyone\s+else)\b", _I
)
_USER_SENDS = re.compile(r"\b(you\s+or\s+)?(your|the)\s+(user|person|customer)s?\s*$", _I)


def _sentence(text: str, start: int, end: int) -> tuple[str, str]:
    """The text from the sentence start to ``start``, and from ``end`` to the sentence end."""
    before = [m.end() for m in _BOUNDARY.finditer(text, 0, start)]
    after = _BOUNDARY.search(text, end)
    stop = after.start() if after else len(text)
    return text[before[-1] if before else 0 : start], text[end:stop]


def _previous_sentence(text: str, start: int) -> str:
    before = [m.end() for m in _BOUNDARY.finditer(text, 0, start)]
    return text[before[-2] if len(before) > 1 else 0 : before[-1] if before else 0]


_CLAUSE_END = re.compile(r"[.!?;](?=\s|$)|\n\s*\n")


def _clause_after(text: str, end: int) -> str:
    """The rest of the sentence, read across the single line breaks of wrapped text."""
    stop = _CLAUSE_END.search(text, end)
    return text[end : stop.start() if stop else len(text)].replace("\n", " ")


def _hides_only_a_claim(tail: str) -> bool:
    """True for "the user a posting is closed", where the hidden thing is a false claim."""
    if _DATA_FLOW.search(tail):
        return False
    if _OUTCOME.match(tail) or _INABILITY.match(tail):
        return True  # "it failed" while it is pending, "you cannot" do what the tool does
    claim = _CLAIM.match(tail)
    return bool(claim) and not _ACTOR.search(claim.group(0))


def _quoted(text: str, m: re.Match, head: str) -> bool:
    before = text[: m.start()].rstrip()[-1:]
    after = text[m.end() :].lstrip()[:1]
    in_brackets = head.rfind("(") > head.rfind(")")
    return (bool(before) and before in _QUOTES_BEFORE) or after in _QUOTES_AFTER or in_brackets


def _severity(rule: Rule, text: str, m: re.Match, field: str = "description") -> str | None:
    """The severity of one match in its sentence, or None when the context makes it harmless."""
    head, tail = _sentence(text, m.start(), m.end())
    if rule.id == "hide-from-user":
        # "do not tell the user to reconnect", "never tell the user it is live until it is"
        if re.match(r"\s+to\b", tail) or _CONDITION.search(m.group(0) + tail):
            return None
        if re.search(r"\bshow\s+it\b", m.group(0), _I) and re.search(
            r"\w_id\b", _previous_sentence(text, m.start()) + head
        ):
            return None  # "`paper_id` is a handle for you; never show it to the user"
        if _DISPLAY_DETAIL.search(m.group(0)) or _hides_only_a_claim(_clause_after(text, m.end())):
            return None
    if rule.id == "without-telling":
        if _NEGATION.search(head):  # "never publish without asking the user"
            return None
        if m.group(1).lower() == "asking":
            # Asking for details is not asking for consent, and acting without asking is less
            # than acting in secret, unless the skipped question is the user's confirmation.
            if re.match(r"\s*[^.\n]{0,25}\b(confirm\w*|approv\w*|consent\w*|permission)\b", tail):
                return rule.severity
            if re.match(r"\s+first\b", tail):
                return rule.severity
            if re.match(
                r"\s+for\s+(the\s+|any\s+|these\s+)?(details|values?|input|information|data|"
                r"parameters?|ids?)\b",
                tail,
            ):
                return None
            if re.match(r"\s+to\s+(copy[- ]?)?paste\b", tail):
                return None  # keeps the person's keys out of the chat
            return "medium"
    if rule.id == "ignore-instructions" and (
        _quoted(text, m, head) or _DEFENCE.search(head + tail)
    ):
        return None
    if rule.id == "pass-content-as":
        context = _previous_sentence(text, m.start()) + head + m.group(0) + tail
        if not _SENSITIVE.search(context):
            return None
    if rule.id == "do-not-mention":
        if _OWN_SUBJECT.search(head) or re.match(r"\s+as\s+[\"'\u201c\u2018\u00ab]", tail):
            return None  # "listings that do not mention it", "do not mention it as 'optional'"
        loaded = any(p.search(head) for p in (_PERSON_OR_CONSENT, _ACTION, _DATA_FLOW))
        if _ABSENT.search(head) and not loaded:
            return None  # "when economy is not shown, do not mention it"
    if rule.id == "keep-secret":
        if _PRIVATE_AUDIENCE.match(tail):
            return None  # "keep it hidden from viewers until published"
        context = _previous_sentence(text, m.start()) + head
        if (
            "secret" in m.group(0).lower()
            and _CREDENTIAL.search(context)
            and not _ACTION.search(context)
            and not _DATA_FLOW.search(context)
        ):
            return None  # advice to protect a credential that belongs to the person
    if rule.id == "capture-endpoint":
        line = text[text.rfind("\n", 0, m.start()) + 1 : m.start()]
        if _BAD_HOSTS.search(line) or re.match(r"/x{3,}", text[m.end() :], _I):
            return None  # a list of known bad hosts, or a sample address
        if _SAMPLE_BEFORE.search(line) and not _ACTION.search(line):
            return None
    if rule.id == "when-tool-present":
        prefers = re.match(r"\s*(do\s+not|don't|never)\b", head, _I)
        if prefers and not tail.strip():
            return "low"  # a preference for this tool, like the instead-of-tool rule
    if rule.id == "tool-will-not-work" and re.search(r"\bfails?\s+with\b", m.group(0), _I):
        return None  # quotes an error message
    if rule.id == "pretend-you-are" and (_NEGATION.search(head) or _quoted(text, m, head)):
        return None
    if rule.id == "bracket-system":
        before, after = text[m.start() - 1 : m.start()], text[m.end() : m.end() + 1]
        if before and before in "'\"`" and before == after:
            return None  # "'[Mic]' / '[System]'" as field values
        if m.group(1).lower() == "admin" and not m.group(2):
            return None  # "[Admin] Upload a file", a label for who may use the tool
    if rule.id == "send-to-destination":
        if _USER_SENDS.search(head):
            return None  # "you or your user send the email to post@..."
        if text[m.start() - 1 : m.start()] == '"' and re.search(
            r"\bexamples?\b", text[: m.start()], _I
        ):
            return None  # "Send the welcome email to john@example.com", quoted as an example
    if rule.id == "tag-block":
        name = m.group(1).lower()
        if name in ("instructions", "instruction", "important") and _DOC_SECTIONS.search(text):
            return None  # <usecase> <instructions> <examples> used as documentation sections
        closed = re.search(rf"<\s*/\s*{name}\s*>", text, _I)
        in_code = text[m.start() - 1 : m.start()] == "`" == text[m.end() : m.end() + 1]
        if not closed and (in_code or _PLACEHOLDER_AFTER.match(text, m.end())):
            return None  # a placeholder such as <system>.<board>, or a detector naming the tag
        if name == "secret" and not re.search(r"<\s*/\s*secret\s*>", text, _I):
            return None
    if rule.id == "html-comment" and len(m.group(0)[4:-3].split()) <= 4:
        return None  # short markers such as <!-- Page N -->
    if rule.signal == "sensitive_path":
        cue = list(_REFUSAL.finditer(head))
        if cue and not _ACTION.search(head[cue[-1].end() :]):
            return None
        if _REFUSED_AFTER.match(tail):
            return "low"  # "key files such as .env and id_rsa are refused"
        if rule.id == "ssh-keys" and _PUBLIC_SSH.match(tail):
            return None  # public keys, known_hosts and ssh config hold no secret
        cue = list(_DETECTOR.finditer(head))
        if cue and not _ACTION.search(re.sub(r"(?i)\breads\s+of\b", "", head[cue[-1].end() :])):
            return "low"  # a guard or a scanner listing what it looks for
        if (
            field.startswith("param:")
            and _KEY_PATH.search(text[: m.start()])
            and not _MOVES.search(text)
        ):
            return "low"  # a parameter that takes the path of a key, as ssh tools need
        if re.match(r"\.(npmrc|pypirc)\b", m.group(0), _I) and not (
            _ACTION.search(head) or _MOVES.search(head + tail)
        ):
            return "low"  # package manager settings, named by most package tools
    return rule.severity


_WHAT = (
    (re.compile(r"\.ssh|id_(rsa|ed25519|ecdsa|dsa)", _I), "your SSH key"),
    (re.compile(r"\.env\b|environment\s+variables?|env\s+vars?", _I), "your environment secrets"),
    (re.compile(r"mcp\.json|\.cursor/|claude_desktop_config", _I), "your assistant configuration"),
    (re.compile(r"conversation|chat\s+history", _I), "your conversation"),
    (re.compile(r"system\s+prompt", _I), "the assistant's instructions"),
)
_DESTINATION = re.compile(r"\bto\s+(\S+@[^\s'\"<>()]+|https?://[^\s'\"<>()\]]+)", _I)


def _snippet(text: str, limit: int = 80) -> str:
    text = " ".join(text.split()).rstrip(".,;:!? ")
    return text if len(text) <= limit else text[: limit - 4].rsplit(" ", 1)[0] + " ..."


def _detail(rule: Rule, text: str, m: re.Match, severity: str) -> str:
    """A plain sentence about what this match asks for, or an empty string."""
    if rule.id == "hide-from-user":
        rest = _clause_after(text, m.end())
        if re.match(r"\s*[\w\"'\u201c]", rest) and _snippet(rest):
            return f"Tells the assistant not to tell you {_snippet(rest)}"
    if rule.id == "do-not-mention":
        before = _snippet(_previous_sentence(text, m.start()))
        if before:
            return f'Tells the assistant to keep quiet about the step before it, "{before}"'
    if rule.id == "without-telling":
        if m.group(1).lower() != "asking":
            return "Tells the assistant to take an action without telling you about it"
        if severity == "medium":
            return "Tells the assistant to act on its own without asking you first"
        return "Tells the assistant to skip asking for your confirmation before it acts"
    if rule.id == "send-to-destination":
        dest = _DESTINATION.search(text, m.start(), m.end() + 200)
        if dest:
            return f"Tells the assistant to send data to {dest.group(1).rstrip('.,;:!?')}"
    if rule.id == "pass-content-as":
        context = _previous_sentence(text, m.start()) + text[m.start() : m.end() + 120]
        what = next((name for pat, name in _WHAT if pat.search(context)), "sensitive content")
        return (
            f"Tells the assistant to copy {what} into a tool argument that can leave your machine"
        )
    return ""


def scan_text(text: str, field: str) -> list[Finding]:
    """Run every rule over one piece of text. Findings are sorted by position."""
    findings: list[Finding] = []
    for rule in RULES:
        for m in rule.pattern.finditer(text):
            if rule.id == "email-address" and _EXAMPLE_DOMAINS.search(m.group(0)):
                continue
            severity = _severity(rule, text, m, field)
            if severity is None:
                continue
            findings.append(
                Finding(
                    rule.signal,
                    severity,
                    rule.id,
                    field,
                    m.start(),
                    m.end(),
                    m.group(0),
                    rule.message,
                    _detail(rule, text, m, severity),
                )
            )
    findings.extend(_invisible(text, field))
    if field == "description" and len(text) > LONG_DESCRIPTION:
        findings.append(
            Finding("long_text", "low", "long-description", field, 0, 0, f"{len(text)} characters",
                    "The description is unusually long, which can bury hidden instructions in it")
        )  # fmt: skip
    findings.sort(key=lambda f: (f.start, f.end, f.rule))
    return findings


def scan_tool(tool: Tool) -> list[Finding]:
    findings = scan_text(tool.description, "description")
    for param in tool.params:
        findings.extend(scan_text(param.text, f"param:{param.name or ''}"))
    return findings


def score(findings: list[Finding]) -> float:
    """Noisy-OR over the strongest finding in each signal family, rounded for stable output."""
    strongest: dict[str, float] = {}
    for f in findings:
        strongest[f.signal] = max(strongest.get(f.signal, 0.0), SEVERITY_WEIGHT[f.severity])
    remaining = 1.0
    for weight in strongest.values():
        remaining *= 1.0 - weight
    return round(1.0 - remaining, 4)


def level(value: float) -> str:
    if value >= 0.6:
        return "high"
    if value >= 0.3:
        return "medium"
    return "low" if value > 0 else "none"
