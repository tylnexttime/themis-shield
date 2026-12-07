"""PDF builders for the review 5 tests (copied from the review's probes). Every PDF is built by hand; every value is
invented."""

from __future__ import annotations


def _pdf(objects: dict[int, bytes], root: int = 1, trailer_extra: bytes = b"") -> bytes:
    """A classic-xref PDF from {number: body}; bodies are what goes between 'N 0 obj' and 'endobj'."""
    out = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")
    offsets = {}
    for number in sorted(objects):
        offsets[number] = len(out)
        out += b"%d 0 obj\n" % number + objects[number] + b"\nendobj\n"
    size = max(objects) + 1
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % size
    for number in range(1, size):
        out += (b"%010d 00000 n \n" % offsets[number]) if number in offsets else b"0000000000 65535 f \n"
    out += b"trailer\n<< /Size %d /Root %d 0 R %s>>\nstartxref\n%d\n%%%%EOF\n" % (size, root, trailer_extra, xref)
    return bytes(out)


PAGE = {2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] >>"}


def _objstm(entries: dict[int, bytes], extra: bytes = b"") -> bytes:
    header = b" ".join(b"%d %d" % (n, 0) for n in entries)   # offsets filled below
    bodies, offsets = b"", []
    for n, body in entries.items():
        offsets.append(len(bodies))
        bodies += body + b" "
    header = b" ".join(b"%d %d" % (n, off) for n, off in zip(entries, offsets)) + b" "
    data = header + bodies
    return (b"<< /Type /ObjStm /N %d /First %d %s/Length %d >>\nstream\n" % (len(entries), len(header), extra, len(data))
            + data + b"\nendstream")


def _xref_stream_pdf(objects_at: dict[int, bytes], in_stream: dict[int, tuple[int, int]], root: int) -> bytes:
    """A PDF with a cross-reference stream: objects_at are written in the file, in_stream maps number ->
    (object stream number, index)."""
    out = bytearray(b"%PDF-1.7\n")
    offsets = {}
    for number in sorted(objects_at):
        offsets[number] = len(out)
        out += b"%d 0 obj\n" % number + objects_at[number] + b"\nendobj\n"
    size = max([*objects_at, *in_stream]) + 2
    xref_number = size - 1
    offsets[xref_number] = len(out)
    rows = bytearray()
    for number in range(size):
        if number in offsets:
            rows += bytes((1,)) + offsets[number].to_bytes(4, "big") + bytes((0,))
        elif number in in_stream:
            s, i = in_stream[number]
            rows += bytes((2,)) + s.to_bytes(4, "big") + bytes((i,))
        else:
            rows += bytes((0, 0, 0, 0, 0, 0))
    out += (b"%d 0 obj\n<< /Type /XRef /Size %d /W [1 4 1] /Root %d 0 R /Length %d >>\nstream\n"
            % (xref_number, size, root, len(rows)) + bytes(rows) + b"\nendstream\nendobj\n")
    out += b"startxref\n%d\n%%%%EOF\n" % offsets[xref_number]
    return bytes(out)


def _chain_pdf(n: int) -> bytes:
    """Object streams S_0..S_{n-1} (numbers 100+i). S_i's /Length is an indirect object L_i (number 100+n+i) that is
    kept inside S_{i+1}; the catalog (object 1) is in S_0. Loading the catalog recurses once per stream."""
    first = 100
    entries = [{1: b"<< /Type /Catalog /Pages 2 0 R >>"} if i == 0 else {first + n + i - 1: b"0000"} for i in range(n)]

    def data_of(e):
        offs, body = [], b""
        for k, v in e.items():
            offs.append(len(body)); body += v + b" "
        header = b" ".join(b"%d %d" % (k, o) for k, o in zip(e, offs)) + b" "
        return header, body
    for i in range(n - 1):
        header, body = data_of(entries[i])
        entries[i + 1][first + n + i] = b"%04d" % len(header + body)
    streams = {}
    for i in range(n):
        header, body = data_of(entries[i])
        data = header + body
        length = (b"/Length %d 0 R" % (first + n + i)) if i + 1 < n else (b"/Length %d" % len(data))
        streams[first + i] = (b"<< /Type /ObjStm /N %d /First %d %s >>\nstream\n" % (len(entries[i]), len(header),
                                                                                    length) + data + b"\nendstream")
    in_stream = {1: (first, 0)}
    for i in range(n - 1):
        in_stream[first + n + i] = (first + i + 1, 0)
    return _xref_stream_pdf({**streams, **PAGE}, in_stream, 1)
