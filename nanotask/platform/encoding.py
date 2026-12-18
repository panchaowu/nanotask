"""UTF-8 first with Windows ANSI/OEM fallback incremental console stream decoding."""

from __future__ import annotations

import codecs
import locale


def console_encoding() -> str:
    getter = getattr(locale, "getencoding", None) or locale.getpreferredencoding
    name = getter() or "utf-8"
    try:
        return codecs.lookup(name).name
    except LookupError:
        return "utf-8"


def decode_output(data: bytes) -> str:
    """Decode console bytes cleanly without crashing on binary or non-UTF8 Windows tool output."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode(console_encoding(), errors="replace")
    return text.replace("\r\n", "\n")


def decode_stream_chunk(
    data: bytes, *, final: bool, encoding: str | None = None
) -> tuple[str, int, str]:
    """Decode a byte chunk without splitting trailing incomplete multi-byte characters."""
    fallback_enc = console_encoding()
    candidates = [encoding or "utf-8"]
    if candidates[0] == "utf-8" and fallback_enc != "utf-8":
        candidates.append(fallback_enc)

    for candidate in candidates:
        decoder = codecs.getincrementaldecoder(candidate)()
        try:
            text = decoder.decode(data, final=final)
        except UnicodeDecodeError:
            continue
        pending_bytes = len(decoder.getstate()[0])
        return text.replace("\r\n", "\n"), len(data) - pending_bytes, candidate

    chosen = encoding or fallback_enc
    return data.decode(chosen, errors="replace").replace("\r\n", "\n"), len(data), chosen
