from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import re
import socket
from dataclasses import dataclass
from html.parser import HTMLParser
from io import BytesIO
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx
from pypdf import PdfReader


class ParseError(ValueError):
    pass


class UnsupportedDocumentError(ParseError):
    pass


class UnsafeUrlError(ValueError):
    pass


class FetchError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class ParsedSection:
    ordinal: int
    text: str
    heading: str | None = None
    heading_path: tuple[str, ...] = ()
    page_number: int | None = None
    source_start: int = 0
    source_end: int = 0
    kind: str = "text"


@dataclass(frozen=True, slots=True)
class ParsedDocument:
    title: str | None
    media_type: str
    sections: tuple[ParsedSection, ...]
    warnings: tuple[str, ...] = ()

    @property
    def text(self) -> str:
        return "\n\n".join(section.text for section in self.sections)


@dataclass(frozen=True, slots=True)
class FetchedResource:
    content: bytes
    final_url: str
    media_type: str
    content_hash: str
    etag: str | None = None
    last_modified: str | None = None


class SafeUrlFetcher:
    def __init__(
        self,
        *,
        max_bytes: int = 50 * 1024 * 1024,
        max_redirects: int = 5,
        timeout_seconds: float = 30,
        user_agent: str = "IntelliWorld/1.0 (+research document importer)",
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.max_bytes = max_bytes
        self.max_redirects = max_redirects
        self.timeout_seconds = timeout_seconds
        self.user_agent = user_agent
        self._client = client

    async def fetch(self, url: str) -> FetchedResource:
        current_url = url
        owns_client = self._client is None
        client = self._client or httpx.AsyncClient(
            timeout=self.timeout_seconds,
            follow_redirects=False,
            trust_env=False,
            headers={
                "user-agent": self.user_agent,
                "accept": "text/html,application/pdf,text/plain,text/markdown",
            },
        )
        try:
            for redirect_number in range(self.max_redirects + 1):
                await validate_public_url(current_url)
                try:
                    async with client.stream("GET", current_url) as response:
                        _validate_response_peer(response)
                        if response.status_code in {301, 302, 303, 307, 308}:
                            if redirect_number >= self.max_redirects:
                                raise FetchError("URL exceeded redirect limit")
                            location = response.headers.get("location")
                            if not location:
                                raise FetchError("redirect response omitted Location")
                            current_url = urljoin(str(response.url), location)
                            continue
                        response.raise_for_status()
                        declared_length = _int_header(response.headers.get("content-length"))
                        if declared_length is not None and declared_length > self.max_bytes:
                            raise FetchError(f"URL payload exceeds {self.max_bytes} bytes")
                        body = bytearray()
                        async for part in response.aiter_bytes():
                            body.extend(part)
                            if len(body) > self.max_bytes:
                                raise FetchError(f"URL payload exceeds {self.max_bytes} bytes")
                        media_type = _normalize_media_type(
                            response.headers.get("content-type"), current_url
                        )
                        content = bytes(body)
                        return FetchedResource(
                            content=content,
                            final_url=str(response.url),
                            media_type=media_type,
                            content_hash=hashlib.sha256(content).hexdigest(),
                            etag=response.headers.get("etag"),
                            last_modified=response.headers.get("last-modified"),
                        )
                except httpx.HTTPStatusError as exc:
                    raise FetchError(f"URL returned HTTP {exc.response.status_code}") from exc
                except httpx.HTTPError as exc:
                    raise FetchError(f"URL fetch failed: {exc}") from exc
            raise FetchError("URL exceeded redirect limit")
        finally:
            if owns_client:
                await client.aclose()


async def validate_public_url(url: str) -> None:
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"}:
        raise UnsafeUrlError("only HTTP(S) URLs are accepted")
    if not parsed.hostname:
        raise UnsafeUrlError("URL hostname is required")
    if parsed.username or parsed.password:
        raise UnsafeUrlError("URLs containing credentials are rejected")
    if parsed.fragment:
        # Fragments do not affect fetching; keeping them out also avoids duplicate
        # document identities for the same response.
        raise UnsafeUrlError("URL fragments are not accepted")
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError as exc:
        raise UnsafeUrlError("URL port is invalid") from exc

    try:
        literal = ipaddress.ip_address(parsed.hostname)
        addresses = [literal]
    except ValueError:
        try:
            infos = await asyncio.to_thread(
                socket.getaddrinfo,
                parsed.hostname,
                port,
                type=socket.SOCK_STREAM,
            )
        except socket.gaierror as exc:
            raise UnsafeUrlError("URL hostname could not be resolved") from exc
        addresses = list({ipaddress.ip_address(str(info[4][0]).split("%", 1)[0]) for info in infos})
    if not addresses:
        raise UnsafeUrlError("URL hostname resolved to no addresses")
    rejected = [str(address) for address in addresses if not address.is_global]
    if rejected:
        raise UnsafeUrlError(f"URL resolves to a non-public address: {', '.join(rejected)}")


def parse_document(
    content: bytes,
    *,
    filename: str | None = None,
    media_type: str | None = None,
) -> ParsedDocument:
    normalized_type = _normalize_media_type(media_type, filename)
    if normalized_type == "application/pdf":
        return parse_pdf(content, filename=filename)
    decoded = _decode_text(content)
    if normalized_type in {"text/markdown", "text/x-markdown"} or (
        filename and Path(filename).suffix.casefold() in {".md", ".markdown"}
    ):
        return parse_markdown(decoded, filename=filename)
    if normalized_type == "text/html":
        return parse_html(decoded)
    if normalized_type.startswith("text/"):
        return parse_text(decoded, filename=filename)
    raise UnsupportedDocumentError(f"unsupported content type '{normalized_type or 'unknown'}'")


def parse_pdf(content: bytes, *, filename: str | None = None) -> ParsedDocument:
    try:
        reader = PdfReader(BytesIO(content))
    except Exception as exc:
        raise ParseError("invalid or encrypted PDF") from exc
    if reader.is_encrypted:
        try:
            if reader.decrypt("") == 0:
                raise ParseError("password-protected PDFs are not supported")
        except Exception as exc:
            raise ParseError("password-protected PDFs are not supported") from exc

    sections: list[ParsedSection] = []
    warnings: list[str] = []
    cursor = 0
    for page_index, page in enumerate(reader.pages, start=1):
        try:
            text = _normalize_text(page.extract_text() or "")
        except Exception as exc:
            warnings.append(f"page {page_index}: text extraction failed ({exc})")
            continue
        if not text:
            warnings.append(f"page {page_index}: no extractable text")
            continue
        sections.append(
            ParsedSection(
                ordinal=len(sections),
                text=text,
                heading=f"Page {page_index}",
                heading_path=(f"Page {page_index}",),
                page_number=page_index,
                source_start=cursor,
                source_end=cursor + len(text),
            )
        )
        cursor += len(text) + 2
    if not sections:
        raise ParseError("PDF contains no extractable text; scanned-image OCR is not supported")
    title = _pdf_title(reader) or (Path(filename).stem if filename else None)
    return ParsedDocument(
        title=title,
        media_type="application/pdf",
        sections=tuple(sections),
        warnings=tuple(warnings),
    )


def parse_markdown(text: str, *, filename: str | None = None) -> ParsedDocument:
    text = _normalize_text(text)
    heading_stack: list[str] = []
    current_heading: str | None = None
    buffer: list[str] = []
    sections: list[ParsedSection] = []
    section_start = 0
    cursor = 0

    def flush(end: int) -> None:
        nonlocal buffer, section_start
        body = "\n".join(buffer).strip()
        if body:
            sections.append(
                ParsedSection(
                    ordinal=len(sections),
                    text=body,
                    heading=current_heading,
                    heading_path=tuple(heading_stack),
                    source_start=section_start,
                    source_end=end,
                )
            )
        buffer = []
        section_start = end

    for line in text.splitlines(keepends=True):
        match = re.match(r"^(#{1,6})\s+(.+?)\s*$", line.rstrip("\n"))
        if match:
            flush(cursor)
            level = len(match.group(1))
            heading = match.group(2).strip()
            heading_stack[level - 1 :] = [heading]
            current_heading = heading
            section_start = cursor + len(line)
        else:
            buffer.append(line.rstrip("\n"))
        cursor += len(line)
    flush(len(text))
    if not sections and text:
        return parse_text(text, filename=filename)
    title = heading_stack[0] if heading_stack else (Path(filename).stem if filename else None)
    return ParsedDocument(
        title=title,
        media_type="text/markdown",
        sections=tuple(sections),
    )


def parse_text(text: str, *, filename: str | None = None) -> ParsedDocument:
    text = _normalize_text(text)
    if not text:
        raise ParseError("document is empty")
    return ParsedDocument(
        title=Path(filename).stem if filename else None,
        media_type="text/plain",
        sections=(
            ParsedSection(
                ordinal=0,
                text=text,
                source_start=0,
                source_end=len(text),
            ),
        ),
    )


def parse_html(html: str) -> ParsedDocument:
    parser = _SectionHTMLParser()
    parser.feed(html)
    parser.close()
    sections = parser.sections()
    if not sections:
        raise ParseError("HTML page contains no extractable text")
    return ParsedDocument(
        title=parser.title,
        media_type="text/html",
        sections=tuple(sections),
    )


class _SectionHTMLParser(HTMLParser):
    _BLOCK_TAGS = {
        "p",
        "div",
        "li",
        "blockquote",
        "pre",
        "article",
        "section",
        "tr",
        "table",
        "br",
    }
    _IGNORED_TAGS = {"script", "style", "noscript", "svg", "canvas"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._ignored_depth = 0
        self._in_title = False
        self._title_parts: list[str] = []
        self._heading_level: int | None = None
        self._heading_parts: list[str] = []
        self._heading_stack: list[str] = []
        self._current: list[str] = []
        self._raw_sections: list[tuple[str | None, tuple[str, ...], str]] = []

    @property
    def title(self) -> str | None:
        title = _collapse_space(" ".join(self._title_parts))
        return title or (self._heading_stack[0] if self._heading_stack else None)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.casefold()
        if tag in self._IGNORED_TAGS:
            self._ignored_depth += 1
            return
        if self._ignored_depth:
            return
        if tag == "title":
            self._in_title = True
        if re.fullmatch(r"h[1-6]", tag):
            self._flush()
            self._heading_level = int(tag[1])
            self._heading_parts = []
        elif tag in self._BLOCK_TAGS:
            self._current.append("\n")

    def handle_endtag(self, tag: str) -> None:
        tag = tag.casefold()
        if tag in self._IGNORED_TAGS:
            self._ignored_depth = max(0, self._ignored_depth - 1)
            return
        if self._ignored_depth:
            return
        if tag == "title":
            self._in_title = False
        if self._heading_level is not None and tag == f"h{self._heading_level}":
            heading = _collapse_space(" ".join(self._heading_parts))
            if heading:
                self._heading_stack[self._heading_level - 1 :] = [heading]
            self._heading_level = None
            self._heading_parts = []
        elif tag in self._BLOCK_TAGS:
            self._current.append("\n")

    def handle_data(self, data: str) -> None:
        if self._ignored_depth:
            return
        if self._in_title:
            self._title_parts.append(data)
        if self._heading_level is not None:
            self._heading_parts.append(data)
        else:
            self._current.append(data)

    def sections(self) -> list[ParsedSection]:
        self._flush()
        sections: list[ParsedSection] = []
        cursor = 0
        for heading, path, text in self._raw_sections:
            sections.append(
                ParsedSection(
                    ordinal=len(sections),
                    text=text,
                    heading=heading,
                    heading_path=path,
                    source_start=cursor,
                    source_end=cursor + len(text),
                )
            )
            cursor += len(text) + 2
        return sections

    def _flush(self) -> None:
        text = _normalize_text("".join(self._current))
        if text:
            self._raw_sections.append(
                (
                    self._heading_stack[-1] if self._heading_stack else None,
                    tuple(self._heading_stack),
                    text,
                )
            )
        self._current = []


def _normalize_media_type(media_type: str | None, name: str | None) -> str:
    if media_type:
        normalized = media_type.split(";", 1)[0].strip().casefold()
        if normalized not in {"application/octet-stream", "binary/octet-stream"}:
            return normalized
    suffix = Path(urlsplit(name or "").path).suffix.casefold()
    return {
        ".pdf": "application/pdf",
        ".html": "text/html",
        ".htm": "text/html",
        ".md": "text/markdown",
        ".markdown": "text/markdown",
        ".txt": "text/plain",
    }.get(suffix, media_type or "application/octet-stream")


def _decode_text(content: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "utf-16"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    return content.decode("utf-8", errors="replace")


def _normalize_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _collapse_space(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _pdf_title(reader: PdfReader) -> str | None:
    try:
        title = getattr(reader.metadata, "title", None)
        return _collapse_space(title) if title else None
    except Exception:
        return None


def _int_header(value: str | None) -> int | None:
    try:
        return int(value) if value is not None else None
    except ValueError:
        return None


def _validate_response_peer(response: httpx.Response) -> None:
    """Verify the connected peer when HTTPX exposes its transport stream.

    DNS is checked before connecting, while this second check closes the common
    DNS-rebinding gap by inspecting the address actually used by httpcore.
    Mock transports do not expose a network stream and remain testable.
    """

    stream = response.extensions.get("network_stream")
    get_extra_info = getattr(stream, "get_extra_info", None)
    if not callable(get_extra_info):
        return
    peer = get_extra_info("server_addr")
    if not peer:
        return
    host = peer[0] if isinstance(peer, tuple) else peer
    try:
        address = ipaddress.ip_address(str(host).split("%", 1)[0])
    except ValueError as exc:
        raise UnsafeUrlError("connected peer address is invalid") from exc
    if not address.is_global:
        raise UnsafeUrlError(f"URL connected to a non-public address: {address}")
