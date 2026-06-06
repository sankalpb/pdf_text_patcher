from __future__ import annotations

import re


def parse_cmap(decoded: bytes) -> tuple[dict[int, str], dict[str, int]]:
    text = decoded.decode("latin1", "replace")
    forward: dict[int, str] = {}

    for block in re.findall(r"beginbfchar(.*?)endbfchar", text, re.S):
        for src, dst in re.findall(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", block):
            forward[int(src, 16)] = chr(int(dst, 16))

    for block in re.findall(r"beginbfrange(.*?)endbfrange", text, re.S):
        array_ranges = re.findall(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*\[(.*?)\]", block, re.S)
        for start_s, end_s, values_s in array_ranges:
            start = int(start_s, 16)
            values = re.findall(r"<([0-9A-Fa-f]+)>", values_s)
            for offset, dst in enumerate(values):
                forward[start + offset] = chr(int(dst, 16))

        block_without_arrays = re.sub(r"<[0-9A-Fa-f]+>\s*<[0-9A-Fa-f]+>\s*\[.*?\]", "", block, flags=re.S)
        for start_s, end_s, base_s in re.findall(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", block_without_arrays):
            start, end, base = int(start_s, 16), int(end_s, 16), int(base_s, 16)
            for code in range(start, end + 1):
                forward[code] = chr(base + code - start)

    inverse: dict[str, int] = {}
    for code, char in forward.items():
        inverse.setdefault(char, code)
    return forward, inverse


def unescape_pdf_literal(data: bytes) -> bytes:
    out = bytearray()
    i = 0
    while i < len(data):
        ch = data[i]
        if ch != 0x5C:
            out.append(ch)
            i += 1
            continue

        i += 1
        if i >= len(data):
            break
        esc = data[i]
        i += 1
        mapping = {
            ord("n"): 0x0A,
            ord("r"): 0x0D,
            ord("t"): 0x09,
            ord("b"): 0x08,
            ord("f"): 0x0C,
            ord("("): ord("("),
            ord(")"): ord(")"),
            ord("\\"): ord("\\"),
        }
        if esc in mapping:
            out.append(mapping[esc])
        elif 48 <= esc <= 55:
            octal = bytes([esc])
            for _ in range(2):
                if i < len(data) and 48 <= data[i] <= 55:
                    octal += bytes([data[i]])
                    i += 1
                else:
                    break
            out.append(int(octal, 8))
        elif esc in (0x0D, 0x0A):
            if esc == 0x0D and i < len(data) and data[i] == 0x0A:
                i += 1
        else:
            out.append(esc)
    return bytes(out)


def escape_pdf_literal(data: bytes) -> bytes:
    out = bytearray(b"(")
    for b in data:
        if b in (ord("("), ord(")"), ord("\\")):
            out.extend(b"\\" + bytes([b]))
        elif b == 0x0A:
            out.extend(b"\\n")
        elif b == 0x0D:
            out.extend(b"\\r")
        elif b == 0x09:
            out.extend(b"\\t")
        elif b == 0x08:
            out.extend(b"\\b")
        elif b == 0x0C:
            out.extend(b"\\f")
        else:
            out.append(b)
    out.extend(b")")
    return bytes(out)


def decode_literal(literal: bytes, cmap: dict[int, str]) -> str:
    if not (literal.startswith(b"(") and literal.endswith(b")")):
        return ""
    raw = unescape_pdf_literal(literal[1:-1])
    chars: list[str] = []
    if len(raw) % 2 == 0:
        for i in range(0, len(raw), 2):
            code = (raw[i] << 8) | raw[i + 1]
            chars.append(cmap.get(code, "\ufffd"))
    else:
        chars.extend(chr(b) for b in raw)
    return "".join(chars)


def encode_literal(text: str, inverse_cmap: dict[str, int]) -> bytes:
    raw = bytearray()
    missing: list[str] = []
    for char in text:
        code = inverse_cmap.get(char)
        if code is None:
            missing.append(char)
            continue
        raw.extend(code.to_bytes(2, "big"))
    if missing:
        uniq = "".join(dict.fromkeys(missing))
        raise ValueError(f"Replacement contains characters unavailable in the embedded font: {uniq!r}")
    return escape_pdf_literal(bytes(raw))
