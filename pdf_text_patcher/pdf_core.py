from __future__ import annotations

from dataclasses import dataclass
import hashlib
import re
import zlib
from pathlib import Path


class PdfPatchError(RuntimeError):
    """Raised for unsupported PDFs or invalid replacement requests."""


@dataclass
class PdfObject:
    number: int
    generation: int
    body: bytes

    @property
    def is_stream(self) -> bool:
        return b"stream" in self.body and b"endstream" in self.body


@dataclass
class StreamInfo:
    dict_bytes: bytes
    data: bytes
    decoded: bytes
    dict_start: int
    dict_end: int
    stream_data_start: int
    stream_data_end: int


OBJ_RE = re.compile(rb"(?ms)^(\d+)\s+(\d+)\s+obj\s*(.*?)\s*endobj")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_objects(data: bytes) -> dict[int, PdfObject]:
    objects: dict[int, PdfObject] = {}
    for match in OBJ_RE.finditer(data):
        number = int(match.group(1))
        generation = int(match.group(2))
        objects[number] = PdfObject(number, generation, match.group(3))
    if not objects:
        raise PdfPatchError("No normal PDF objects found. Compressed object streams are unsupported in v1.")
    return objects


def parse_stream(obj: PdfObject) -> StreamInfo:
    body = obj.body
    stream_pos = body.find(b"stream")
    endstream_pos = body.rfind(b"endstream")
    if stream_pos < 0 or endstream_pos < 0:
        raise PdfPatchError(f"Object {obj.number} is not a stream.")

    dict_start = body.find(b"<<")
    dict_end = body.rfind(b">>", 0, stream_pos)
    if dict_start < 0 or dict_end < 0:
        raise PdfPatchError(f"Object {obj.number} has an unsupported stream dictionary.")
    dict_end += 2

    data_start = stream_pos + len(b"stream")
    if body[data_start : data_start + 2] == b"\r\n":
        data_start += 2
    elif body[data_start : data_start + 1] in (b"\r", b"\n"):
        data_start += 1

    data_end = endstream_pos
    while data_end > data_start and body[data_end - 1 : data_end] in (b"\r", b"\n"):
        data_end -= 1

    raw = body[data_start:data_end]
    dict_bytes = body[dict_start:dict_end]
    decoded = zlib.decompress(raw) if b"/FlateDecode" in dict_bytes else raw
    return StreamInfo(dict_bytes, raw, decoded, dict_start, dict_end, data_start, data_end)


def make_stream_body(original: PdfObject, decoded: bytes) -> bytes:
    info = parse_stream(original)
    encoded = zlib.compress(decoded)
    new_dict = re.sub(rb"/Length\s+\d+", b"/Length " + str(len(encoded)).encode("ascii"), info.dict_bytes)
    if new_dict == info.dict_bytes and b"/Length" not in info.dict_bytes:
        new_dict = info.dict_bytes[:-2] + b"/Length " + str(len(encoded)).encode("ascii") + b">>"
    return new_dict + b"\r\nstream\r\n" + encoded + b"\r\nendstream"


def write_pdf(path: Path, objects: dict[int, PdfObject], root_obj: int | None = None, info_obj: int | None = None) -> None:
    ordered = [objects[k] for k in sorted(objects)]
    max_obj = max(objects)
    offsets: dict[int, int] = {}
    out = bytearray(b"%PDF-1.7\r\n%\xa1\xb3\xc5\xd7\r\n")
    for obj in ordered:
        offsets[obj.number] = len(out)
        out.extend(f"{obj.number} {obj.generation} obj\r\n".encode("ascii"))
        out.extend(obj.body.strip())
        out.extend(b"\r\nendobj\r\n")

    xref_offset = len(out)
    out.extend(f"xref\r\n0 {max_obj + 1}\r\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \r\n")
    for number in range(1, max_obj + 1):
        if number in offsets:
            out.extend(f"{offsets[number]:010d} 00000 n \r\n".encode("ascii"))
        else:
            out.extend(b"0000000000 65535 f \r\n")

    trailer_parts = [f"/Size {max_obj + 1}"]
    if root_obj:
        trailer_parts.append(f"/Root {root_obj} 0 R")
    if info_obj:
        trailer_parts.append(f"/Info {info_obj} 0 R")
    trailer = "<< " + " ".join(trailer_parts) + " >>"
    out.extend(f"trailer\r\n{trailer}\r\nstartxref\r\n{xref_offset}\r\n%%EOF\r\n".encode("ascii"))
    path.write_bytes(bytes(out))


def find_root_info(data: bytes) -> tuple[int | None, int | None]:
    trailer_pos = data.rfind(b"trailer")
    if trailer_pos < 0:
        return None, None
    trailer = data[trailer_pos : trailer_pos + 1000]
    root = re.search(rb"/Root\s+(\d+)\s+0\s+R", trailer)
    info = re.search(rb"/Info\s+(\d+)\s+0\s+R", trailer)
    return (int(root.group(1)) if root else None, int(info.group(1)) if info else None)
