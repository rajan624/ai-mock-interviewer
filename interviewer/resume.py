"""Resume intake: PDF upload, pasted text, or a public link (direct PDF or Google Drive share link).

Privacy: before anything is stored or sent to the LLM, emails, phone numbers and URLs are removed
(free-tier LLM data may be used by the provider).
Security: link fetching only allows https to public IPs (SSRF guard) and caps the size.
"""
import io
import ipaddress
import re
import socket
from urllib.parse import urlparse

import httpx
from pypdf import PdfReader

MAX_CHARS = 12000
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
PHONE = re.compile(r"(?<!\d)(?:\+?\d[\d\s().-]{8,}\d)(?!\d)")
URL = re.compile(r"https?://\S+|www\.\S+|linkedin\.com/\S+|github\.com/\S+", re.I)
DRIVE = re.compile(r"drive\.google\.com/(?:file/d/|open\?id=)([\w-]+)")


class ResumeError(Exception):
    pass


def scrub(text: str) -> str:
    text = EMAIL.sub("[email]", text)
    text = URL.sub("[link]", text)
    text = PHONE.sub("[phone]", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()[:MAX_CHARS]


def from_pdf(data: bytes) -> str:
    try:
        reader = PdfReader(io.BytesIO(data))
        text = "\n".join((p.extract_text() or "") for p in reader.pages[:6])
    except Exception as exc:  # noqa: BLE001
        raise ResumeError("Could not read the PDF. Please paste the text instead.") from exc
    if len(text.strip()) < 50:
        raise ResumeError("No text found in the PDF (scanned image?). Please paste the text instead.")
    return scrub(text)


def from_text(text: str) -> str:
    if len(text.strip()) < 50:
        raise ResumeError("The resume text is too short.")
    return scrub(text)


def _public_host(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, 443)
    except socket.gaierror:
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            return False
    return True


def normalise_link(url: str) -> str:
    m = DRIVE.search(url)
    if m:
        return f"https://drive.google.com/uc?export=download&id={m.group(1)}"
    return url


def from_link(url: str, max_bytes: int, transport=None) -> str:
    url = normalise_link(url.strip())
    p = urlparse(url)
    if p.scheme != "https" or not p.hostname:
        raise ResumeError("Only https links are supported.")
    if transport is None and not _public_host(p.hostname):
        raise ResumeError("This link is not allowed.")
    try:
        # follow_redirects off: a redirect could point to an internal address
        with httpx.Client(timeout=10, follow_redirects=False, transport=transport) as c:
            r = c.get(url)
            hops = 0
            while r.is_redirect and hops < 3:
                nxt = urlparse(str(r.next_request.url))
                if nxt.scheme != "https" or (transport is None and not _public_host(nxt.hostname or "")):
                    raise ResumeError("This link redirect is not allowed.")
                r = c.get(str(r.next_request.url))
                hops += 1
    except httpx.HTTPError as exc:
        raise ResumeError("Could not open the link. Is the file public?") from exc
    if r.status_code != 200:
        raise ResumeError("Could not open the link. In Google Drive, share it as 'Anyone with the link'.")
    data = r.content[: max_bytes + 1]
    if len(data) > max_bytes:
        raise ResumeError("The file is too large.")
    if data[:4] == b"%PDF":
        return from_pdf(data)
    ctype = r.headers.get("content-type", "")
    if "text/plain" in ctype:
        return from_text(data.decode(errors="ignore"))
    raise ResumeError("The link did not return a PDF. Please upload the PDF.")


def project_lines(text: str, n: int = 4) -> list[str]:
    """Offline fallback: pick lines that look like project / work bullets."""
    lines = [l.strip(" •-*\t") for l in text.splitlines()]
    verbs = ("built", "developed", "designed", "led", "implemented", "created", "migrated", "optimi",
             "worked", "integrated", "automated", "reduced", "improved")
    good = [l for l in lines if 40 <= len(l) <= 220 and any(v in l.lower() for v in verbs)]
    return good[:n]
