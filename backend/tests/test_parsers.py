import httpx
import pytest

from app.services import parsers
from app.services.parsers import FetchError, ParseError, SafeUrlFetcher, UnsafeUrlError


def test_parse_markdown_preserves_heading_paths_and_title() -> None:
    document = parsers.parse_markdown(
        "# Title\nIntro\n\n## Method\nBody\n\n### Detail\nDeep",
        filename="paper.md",
    )

    assert document.title == "Title"
    assert [section.heading for section in document.sections] == ["Title", "Method", "Detail"]
    assert [section.heading_path for section in document.sections] == [
        ("Title",),
        ("Title", "Method"),
        ("Title", "Method", "Detail"),
    ]


def test_parse_html_ignores_script_content_and_tracks_heading_context() -> None:
    document = parsers.parse_html(
        """
        <html>
          <head>
            <title>DeltaGraph Notes</title>
            <script>window.bad = "ignore me"</script>
          </head>
          <body>
            <h1>Overview</h1>
            <p>Intro text</p>
            <h2>Findings</h2>
            <div>Observed effect</div>
          </body>
        </html>
        """
    )

    assert document.title == "DeltaGraph Notes"
    assert all("ignore me" not in section.text for section in document.sections)
    assert [section.text for section in document.sections][-2:] == [
        "Intro text",
        "Observed effect",
    ]
    assert [section.heading_path for section in document.sections][-2:] == [
        ("Overview",),
        ("Overview", "Findings"),
    ]


@pytest.mark.asyncio
async def test_validate_public_url_rejects_non_public_literal_address() -> None:
    with pytest.raises(UnsafeUrlError, match="non-public address"):
        await parsers.validate_public_url("http://127.0.0.1/resource")


@pytest.mark.asyncio
async def test_safe_url_fetcher_follows_redirects_and_normalizes_media_type(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _allow(_: str) -> None:
        return None

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == "https://example.com/start":
            return httpx.Response(
                302,
                headers={"location": "/paper.md"},
                request=request,
            )
        return httpx.Response(
            200,
            headers={"content-type": "text/markdown; charset=utf-8", "etag": "abc"},
            content=b"# Title\nBody",
            request=request,
        )

    monkeypatch.setattr(parsers, "validate_public_url", _allow)
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))

    fetched = await SafeUrlFetcher(client=client).fetch("https://example.com/start")

    assert fetched.final_url == "https://example.com/paper.md"
    assert fetched.media_type == "text/markdown"
    assert fetched.etag == "abc"
    await client.aclose()


@pytest.mark.asyncio
async def test_safe_url_fetcher_rejects_payloads_over_size_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _allow(_: str) -> None:
        return None

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-length": "11", "content-type": "text/plain"},
            content=b"hello world",
            request=request,
        )

    monkeypatch.setattr(parsers, "validate_public_url", _allow)
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))

    with pytest.raises(FetchError, match="exceeds 10 bytes"):
        await SafeUrlFetcher(client=client, max_bytes=10).fetch("https://example.com/file.txt")

    await client.aclose()


def test_parse_text_rejects_empty_document() -> None:
    with pytest.raises(ParseError, match="document is empty"):
        parsers.parse_text(" \n\t ")
