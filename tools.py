import html
import json
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from html.parser import HTMLParser
from pathlib import Path

SUPPORTED_TEXT_EXTS = {
    ".txt", ".md", ".csv", ".json", ".py", ".js", ".ts", ".html", ".css", ".log", ".xml", ".yaml", ".yml"
}
SUPPORTED_DOC_EXTS = {".pdf", ".docx"} | SUPPORTED_TEXT_EXTS


def split_message(text: str, limit: int = 3900) -> list[str]:
    """Split long replies cleanly without cutting mid-sentence or dropping content."""
    text = (text or "").strip()
    if not text:
        return [""]
    if len(text) <= limit:
        return [text]

    chunks: list[str] = []
    remaining = text
    while len(remaining) > limit:
        window = remaining[:limit]
        split_at = window.rfind("\n\n")
        if split_at < limit // 3:
            split_at = window.rfind("\n")
        if split_at < limit // 3:
            split_at = window.rfind(" ")
        if split_at < limit // 4:
            split_at = limit
        chunks.append(remaining[:split_at].rstrip())
        remaining = remaining[split_at:].lstrip()
    if remaining:
        chunks.append(remaining)
    return chunks


def _read_docx_pure_python(path: str) -> str:
    """Read .docx paragraphs and tables without needing python-docx/lxml."""
    lines: list[str] = []
    with zipfile.ZipFile(path) as zf:
        if "word/document.xml" not in zf.namelist():
            return ""
        xml_bytes = zf.read("word/document.xml")
    root = ET.fromstring(xml_bytes)
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    for p in root.findall(".//w:p", ns):
        texts = [t.text for t in p.findall(".//w:t", ns) if t.text]
        if texts:
            lines.append("".join(texts))
    return "\n".join(lines)


def read_document_text(path: str) -> str:
    """Extract text from PDF, DOCX, TXT, and source code files (Termux-safe)."""
    ext = Path(path).suffix.lower()
    if ext == ".pdf":
        try:
            from pypdf import PdfReader
            return "\n".join((p.extract_text() or "") for p in PdfReader(path).pages).strip()
        except ImportError:
            raise RuntimeError("PDF oqıw ushın `pip install pypdf` ornatılıwı kerek.")
    if ext == ".docx":
        try:
            from docx import Document
            doc = Document(path)
            lines = [p.text for p in doc.paragraphs if p.text]
            for table in doc.tables:
                lines.extend(" | ".join(c.text.strip() for c in row.cells) for row in table.rows)
            return "\n".join(lines).strip()
        except ImportError:
            return _read_docx_pure_python(path).strip()
    if ext in SUPPORTED_TEXT_EXTS:
        return Path(path).read_text(encoding="utf-8", errors="ignore").strip()
    raise ValueError(f"Qollap-quwatlanbaytuǵın fayl túri: {ext}")


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._skip = False
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in ("script", "style", "noscript", "svg"):
            self._skip = True
        elif tag in ("p", "br", "div", "li", "h1", "h2", "h3", "h4", "tr"):
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style", "noscript", "svg"):
            self._skip = False

    def handle_data(self, data: str) -> None:
        if not self._skip and data.strip():
            self._parts.append(data.strip() + " ")

    def text(self) -> str:
        raw = html.unescape("".join(self._parts))
        return re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]+", " ", raw)).strip()


def extract_urls(text: str) -> list[str]:
    return re.findall(r"https?://[^\s<>\"')]+", text or "")


def fetch_url_text(url: str, max_chars: int = 8000) -> str:
    """Safely fetch readable text from an HTTP/HTTPS web page."""
    if not url.startswith(("http://", "https://")):
        return ""
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 Chrome/124.0 Safari/537.36"},
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        ctype = (resp.headers.get("Content-Type") or "").lower()
        raw = resp.read(250_000).decode("utf-8", errors="ignore")
    if "html" in ctype or "<html" in raw[:500].lower():
        parser = _TextExtractor()
        parser.feed(raw)
        return parser.text()[:max_chars]
    return raw[:max_chars].strip()


def _ddg_html_search(query: str, max_results: int = 5) -> list[str]:
    """Pure-Python DuckDuckGo HTML search fallback (no Rust/C dependencies)."""
    encoded = urllib.parse.urlencode({"q": query[:280]})
    req = urllib.request.Request(
        f"https://html.duckduckgo.com/html/?{encoded}",
        headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/124.0 Safari/537.36"},
    )
    with urllib.request.urlopen(req, timeout=8) as resp:
        body = resp.read().decode("utf-8", errors="ignore")

    results: list[str] = []
    # Match result links and snippets cleanly
    blocks = re.findall(
        r'<a[^>]*class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>.*?<a[^>]*class="result__snippet"[^>]*>(.*?)</a>',
        body,
        flags=re.DOTALL,
    )
    for href, title_html, snip_html in blocks[:max_results]:
        title = html.unescape(re.sub(r"<[^>]+>", "", title_html)).strip()
        snip = html.unescape(re.sub(r"<[^>]+>", "", snip_html)).strip()
        if "uddg=" in href:
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(href).query)
            href = qs.get("uddg", [href])[0]
        if title or snip:
            results.append(f"{title}: {snip} ({href})")
    return results


def _wikipedia_search(query: str, max_results: int = 3) -> list[str]:
    """Fallback search across Karakalpak, Uzbek, and English Wikipedia APIs."""
    results: list[str] = []
    for lang in ("kaa", "uz", "en"):
        if len(results) >= max_results:
            break
        try:
            q = urllib.parse.quote(query[:200])
            url = (
                f"https://{lang}.wikipedia.org/w/api.php?"
                f"action=query&list=search&srsearch={q}&utf8=1&format=json&srlimit=2"
            )
            req = urllib.request.Request(url, headers={"User-Agent": "AzizAgent/1.0"})
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            for item in data.get("query", {}).get("search", []):
                title = item.get("title", "")
                snip = html.unescape(re.sub(r"<[^>]+>", "", item.get("snippet", ""))).strip()
                page_url = f"https://{lang}.wikipedia.org/wiki/{urllib.parse.quote(title.replace(' ', '_'))}"
                results.append(f"[Wikipedia {lang}] {title}: {snip} ({page_url})")
        except Exception:
            continue
    return results[:max_results]


def web_search(query: str, max_results: int = 5) -> str:
    """Termux-reliable web search using ddgs if present, else pure-Python DDG + Wikipedia."""
    query = (query or "").strip()[:300]
    if not query:
        return ""

    # 1. Optional ddgs / duckduckgo_search
    for mod_name in ("ddgs", "duckduckgo_search"):
        try:
            mod = __import__(mod_name, fromlist=["DDGS"])
            DDGS = getattr(mod, "DDGS")
            res = list(DDGS().text(query, max_results=max_results))
            if res:
                return "\n".join(
                    f"{x.get('title', '')}: {x.get('body', '')} ({x.get('href', '')})" for x in res
                )
        except Exception:
            pass

    # 2. Pure-Python DuckDuckGo HTML fallback
    try:
        ddg_lines = _ddg_html_search(query, max_results=max_results)
        if ddg_lines:
            return "\n".join(ddg_lines)
    except Exception:
        pass

    # 3. Wikipedia API fallback
    wiki_lines = _wikipedia_search(query, max_results=max_results)
    return "\n".join(wiki_lines)


def parse_reminder_time(hhmm: str) -> str:
    """Validate and normalize HH:MM (00:00 .. 23:59)."""
    m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*", hhmm or "")
    if not m:
        raise ValueError("Waqıt formatı HH:MM bolıwı kerek (mısalı 20:00)")
    h, mn = int(m.group(1)), int(m.group(2))
    if not (0 <= h <= 23 and 0 <= mn <= 59):
        raise ValueError("Saat 0-23, minut 0-59 aralıǵında bolıwı kerek")
    return f"{h:02d}:{mn:02d}"
