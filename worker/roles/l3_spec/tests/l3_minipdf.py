"""시험용 최소 PDF 만들기 (외부 라이브러리 없음).

표준 Type1 Helvetica 폰트로 ASCII 글자 줄만 쓴다. worker는 pypdf로 읽으므로, pymupdf 없이
`pytest worker`만 설치해도 시험이 돈다 (CI·팀원 환경). 한글은 쓰지 못한다 — 한글 원문 시험은 실제 원본이 있을 때만.
"""
from __future__ import annotations

from pathlib import Path


def _esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def write_pdf(path: Path, pages: list[list[str | list[tuple[int, str]]]]) -> Path:
    """pages[i]는 i+1쪽에 위에서 아래로 쓸 줄들. 빈 쪽([])도 된다.
    줄이 [(x, 글자), ...]이면 같은 높이에 그 순서대로 쓴다 (화면 순서와 저장 순서가 다른 PDF)."""
    pages = [[[(72, x)] if isinstance(x, str) else x for x in lines] for lines in pages]
    for lines in pages:
        for s in (s for line in lines for _, s in line):
            if not s.isascii():
                raise ValueError(f"ASCII 글자만 쓴다: {s!r}")
    objs: list[bytes] = []
    n = len(pages)
    kids = " ".join(f"{3 + 2 * i} 0 R" for i in range(n))
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objs.append(f"<< /Type /Pages /Kids [{kids}] /Count {n} >>".encode())
    font_id = 3 + 2 * n
    for i, lines in enumerate(pages):
        body = "".join(f"BT /F1 12 Tf {x} {770 - 14 * k} Td ({_esc(s)}) Tj ET\n"
                       for k, line in enumerate(lines) for x, s in line).encode()
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents {4 + 2 * i} 0 R "
                    f"/Resources << /Font << /F1 {font_id} 0 R >> >> >>".encode())
        objs.append(b"<< /Length %d >>\nstream\n" % len(body) + body + b"endstream")
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for k, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{k} 0 obj\n".encode() + o + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{x:010d} 00000 n \n".encode() for x in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    Path(path).write_bytes(bytes(out))
    return Path(path)
