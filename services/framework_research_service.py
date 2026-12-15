"""Generic public-source retrieval for framework ingestion.

The service deliberately does not contain framework-specific extraction rules.
It retrieves analyst-provided URLs and relevant linked publications, then
passes the collected source text to the configured AI extraction pipeline.
"""

import asyncio
import ipaddress
import logging
import mimetypes
import socket
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import PurePosixPath
from urllib.parse import urlencode, urljoin, urlparse, urlunparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

from evidence_checker import extract_evidence

logger = logging.getLogger(__name__)

MAX_DOWNLOAD_SIZE = 15 * 1024 * 1024
MAX_TEXT_LENGTH = 180000
MAX_SOURCE_TEXT_LENGTH = 90000
MAX_RESULTS = 8
MAX_RETRIEVALS = 5
MAX_LINKED_SOURCES = 6

USER_AGENT = "Mozilla/5.0 VIGILANT-FrameworkResearch/2.0"
SUPPORTED_DOCUMENT_EXTENSIONS = {
    ".pdf", ".docx", ".pptx", ".xlsx", ".txt", ".csv", ".log",
    ".png", ".jpg", ".jpeg", ".webp", ".bmp",
}
CONTENT_TYPE_EXTENSIONS = {
    "application/pdf": ".pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
    "text/plain": ".txt",
    "text/csv": ".csv",
}

# Publisher domains supplement the generic government / intergovernmental
# domain checks in is_official(). This is a discovery allowlist, not an
# extraction allowlist: analyst-supplied public URLs can use any public host.
OFFICIAL_DOMAINS = {
    "iso.org", "www.iso.org", "iec.ch", "www.iec.ch",
    "ietf.org", "www.ietf.org", "cisecurity.org", "www.cisecurity.org",
    "pcisecuritystandards.org", "www.pcisecuritystandards.org",
    "isaca.org", "www.isaca.org", "aicpa-cima.com",
    "cloudsecurityalliance.org", "www.cloudsecurityalliance.org",
}

RELEVANT_LINK_TERMS = (
    "framework", "standard", "control", "requirement", "catalog",
    "catalogue", "publication", "download", "full text", "full-text",
    "specification", "security", "privacy", "compliance", "annex",
    "appendix", "guidance", "assessment", "implementation", "pdf",
)
IRRELEVANT_LINK_TERMS = (
    "privacy policy", "cookie", "terms of use", "contact", "careers",
    "newsletter", "donate", "login", "sign in", "facebook", "linkedin",
    "twitter", "youtube", "accessibility", "press release",
)
SEARCH_STOPWORDS = {
    "the", "and", "for", "with", "from", "that", "this", "into", "about",
    "find", "search", "show", "list", "all", "please", "need", "want",
    "framework", "standard", "requirements", "controls", "control", "official",
    "source", "sources", "document", "documents", "version", "edition",
}


def validate_public_url(url):
    parsed = urlparse((url or "").strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("Only valid public HTTP/HTTPS URLs are allowed.")
    if parsed.username or parsed.password:
        raise ValueError("URLs containing credentials are not allowed.")
    if parsed.port and not (1 <= parsed.port <= 65535):
        raise ValueError("Invalid URL port.")

    addresses = socket.getaddrinfo(
        parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80),
        type=socket.SOCK_STREAM,
    )
    if not addresses:
        raise ValueError("The supplied host did not resolve to a public address.")
    for address in addresses:
        ip = ipaddress.ip_address(address[4][0])
        if not ip.is_global:
            raise ValueError("Non-public network address blocked.")
    return url


class SafeRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        validate_public_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class SourcePageParser(HTMLParser):
    """Extract visible text and anchor links from a retrieved HTML page."""

    SKIP_TAGS = {"script", "style", "noscript", "svg", "nav", "footer"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.links = []
        self.skip_depth = 0
        self.current_link = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in self.SKIP_TAGS:
            self.skip_depth += 1
        if tag == "a" and attrs.get("href"):
            self.current_link = {"href": attrs["href"], "text": ""}
        if tag in {"p", "div", "li", "tr", "br", "h1", "h2", "h3", "h4"}:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP_TAGS and self.skip_depth:
            self.skip_depth -= 1
        if tag == "a" and self.current_link is not None:
            self.current_link["text"] = " ".join(self.current_link["text"].split())
            self.links.append(self.current_link)
            self.current_link = None

    def handle_data(self, data):
        value = " ".join((data or "").split())
        if not value:
            return
        if not self.skip_depth:
            self.parts.append(value)
        if self.current_link is not None:
            self.current_link["text"] += " " + value


def _filename_for_url(url, content_type):
    path_name = PurePosixPath(urlparse(url).path).name
    if path_name and "." in path_name:
        return path_name[:180]
    extension = CONTENT_TYPE_EXTENSIONS.get(
        (content_type or "").split(";", 1)[0].strip().lower(),
        mimetypes.guess_extension((content_type or "").split(";", 1)[0].strip()) or ".txt",
    )
    return "framework-source" + extension


def _fetch_bytes(url):
    safe_url = validate_public_url(url)
    request = Request(
        safe_url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/pdf,application/xhtml+xml,application/vnd.openxmlformats-officedocument.*,text/plain,*/*",
        },
    )
    opener = build_opener(SafeRedirectHandler())
    with opener.open(request, timeout=35) as response:
        final_url = response.geturl()
        validate_public_url(final_url)
        content_type = response.headers.get("Content-Type", "").lower()
        content = response.read(MAX_DOWNLOAD_SIZE + 1)
    if len(content) > MAX_DOWNLOAD_SIZE:
        raise ValueError("Source exceeds the 15 MB retrieval limit.")
    if not content:
        raise ValueError("Source returned an empty response.")
    return final_url, content_type, content


def _extract_source(url, content_type, content, title_hint=None):
    parsed = urlparse(url)
    path_extension = PurePosixPath(parsed.path).suffix.lower()
    content_type_base = (content_type or "").split(";", 1)[0].strip().lower()
    is_html = "text/html" in content_type_base or "xhtml" in content_type_base
    is_pdf = "application/pdf" in content_type_base or content.startswith(b"%PDF") or path_extension == ".pdf"

    if is_pdf:
        filename = _filename_for_url(url, content_type or "application/pdf")
        if not filename.lower().endswith(".pdf"):
            filename += ".pdf"
        extracted = extract_evidence(filename, content)
        text = (extracted.get("text") or "").strip()
        if extracted.get("readability") != "Text Extracted":
            raise ValueError("PDF text could not be extracted reliably.")
        title = title_hint or filename
        links = []
    elif path_extension in SUPPORTED_DOCUMENT_EXTENSIONS or any(
        content_type_base.startswith(prefix) for prefix in (
            "application/vnd.openxmlformats-officedocument.",
        )
    ):
        filename = _filename_for_url(url, content_type)
        if PurePosixPath(filename).suffix.lower() not in SUPPORTED_DOCUMENT_EXTENSIONS:
            raise ValueError("The linked document format is not supported for extraction.")
        extracted = extract_evidence(filename, content)
        text = (extracted.get("text") or "").strip()
        if extracted.get("readability") != "Text Extracted":
            raise ValueError("The linked document text could not be extracted reliably.")
        title = title_hint or filename
        links = []
    elif is_html or not content_type_base or "text/plain" in content_type_base:
        parser = SourcePageParser()
        parser.feed(content.decode("utf-8", errors="replace"))
        text = "\n".join(parser.parts).strip()
        title = title_hint or (parsed.hostname or "Web source")
        links = parser.links
    else:
        raise ValueError(f"Unsupported source content type: {content_type_base or 'unknown'}.")

    # A discovery/landing page can be mostly navigation while linking to
    # the actual downloadable publication. Keep its links so those sources
    # can still be retrieved and extracted below.
    if len(text) < 80 and not (is_html and links):
        raise ValueError("Source contains insufficient readable text and no extractable linked publications.")
    return {
        "title": title,
        "url": url,
        "text": text[:MAX_SOURCE_TEXT_LENGTH],
        "characters_retrieved": len(text),
        "links": links,
    }


def _host_is_related(candidate_url, base_url):
    candidate_host = (urlparse(candidate_url).hostname or "").lower().removeprefix("www.")
    base_host = (urlparse(base_url).hostname or "").lower().removeprefix("www.")
    return bool(
        candidate_host and base_host and (
            candidate_host == base_host
            or candidate_host.endswith("." + base_host)
            or base_host.endswith("." + candidate_host)
        )
    )


def _rank_link(link, base_url):
    href = (link.get("href") or "").strip()
    label = (link.get("text") or "").strip().lower()
    if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
        return None
    searchable = (label + " " + href).lower()
    if any(term in searchable for term in IRRELEVANT_LINK_TERMS):
        return None

    absolute = urljoin(base_url, href)
    parsed = urlparse(absolute)
    if parsed.scheme not in {"http", "https"}:
        return None
    absolute = urlunparse(parsed._replace(fragment=""))
    extension = PurePosixPath(parsed.path).suffix.lower()
    is_document = extension in SUPPORTED_DOCUMENT_EXTENSIONS
    related = _host_is_related(absolute, base_url)
    term_hits = sum(1 for term in RELEVANT_LINK_TERMS if term in searchable)
    external_download = "download" in searchable and term_hits >= 2
    if not is_document and not related and not external_download:
        return None
    if not is_document and term_hits == 0:
        return None

    score = (8 if is_document else 0) + (4 if related else 0) + term_hits
    return score, absolute, (link.get("text") or "").strip() or PurePosixPath(parsed.path).name or parsed.hostname


def retrieve_user_url(url):
    """Retrieve an analyst-provided URL plus relevant linked publications.

    HTML pages are treated as discovery pages: relevant linked standards,
    annexes, catalogues and downloadable documents are fetched as additional
    source material. Direct documents are extracted as supplied. All links and
    redirects pass public-address validation to reduce SSRF risk.
    """
    final_url, content_type, content = _fetch_bytes((url or "").strip())
    primary = _extract_source(final_url, content_type, content)
    collected = [{key: primary[key] for key in ("title", "url", "text", "characters_retrieved")}]
    failures = []

    ranked = []
    seen = {final_url}
    for link in primary.get("links", []):
        candidate = _rank_link(link, final_url)
        if not candidate:
            continue
        score, candidate_url, title = candidate
        if candidate_url in seen:
            continue
        seen.add(candidate_url)
        ranked.append((score, candidate_url, title))

    ranked.sort(key=lambda item: (-item[0], item[1]))
    for _, candidate_url, title in ranked[:MAX_LINKED_SOURCES]:
        try:
            linked_url, linked_type, linked_content = _fetch_bytes(candidate_url)
            linked = _extract_source(linked_url, linked_type, linked_content, title_hint=title)
            collected.append({key: linked[key] for key in ("title", "url", "text", "characters_retrieved")})
        except Exception as exc:
            logger.warning(
                "Linked framework source could not be retrieved | host=%s | error=%s | detail=%s",
                urlparse(candidate_url).hostname,
                type(exc).__name__,
                str(exc)[:300],
            )
            failures.append({
                "title": title,
                "url": candidate_url,
                "reason": f"{type(exc).__name__}: {str(exc)[:240]}",
            })

    combined_parts = []
    total_chars = 0
    for item in collected:
        header = f"SOURCE TITLE: {item['title']}\nSOURCE URL: {item['url']}\nSOURCE TEXT:\n"
        remaining = MAX_TEXT_LENGTH - total_chars - len(header)
        if remaining <= 0:
            break
        body = item["text"][:remaining]
        combined_parts.append(header + body)
        total_chars += len(header) + len(body)

    combined_text = "\n\n--- NEXT SOURCE ---\n\n".join(combined_parts).strip()
    if len(combined_text) < 100:
        raise ValueError("The supplied URL and its linked resources contain insufficient readable text.")

    return {
        "title": primary["title"],
        "url": final_url,
        "text": combined_text,
        "characters_retrieved": len(combined_text),
        "sources": [
            {key: item[key] for key in ("title", "url", "characters_retrieved")}
            for item in collected
        ],
        "failed_sources": failures,
        "warnings": ([
            f"{len(failures)} linked resource(s) could not be retrieved; review the source list for coverage."
        ] if failures else []) + ([
            "The source text exceeded the retrieval processing limit and was truncated."
        ] if (
            sum(len(item["text"]) for item in collected) > MAX_TEXT_LENGTH
            or any(item["characters_retrieved"] > len(item["text"]) for item in collected)
        ) else []),
    }


def is_official(url):
    host = (urlparse(url).hostname or "").lower().removeprefix("www.")
    known_domains = {domain.removeprefix("www.") for domain in OFFICIAL_DOMAINS}
    if any(host == domain or host.endswith("." + domain) for domain in known_domains):
        return True
    return (
        host.endswith(".gov") or host == "gov"
        or host.endswith(".gov.uk") or host.endswith(".gov.au")
        or host.endswith(".gc.ca") or host.endswith(".europa.eu")
    )


def search_official_sources(framework_name, edition, official_only=True):
    query = " ".join(filter(None, [
        framework_name,
        edition,
        "official framework standard controls requirements publication PDF",
    ]))
    search_url = "https://www.bing.com/search?" + urlencode({
        "q": query,
        "format": "rss",
        "mkt": "en-US",
    })
    request = Request(
        search_url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/rss+xml, application/xml, text/xml",
        },
    )
    opener = build_opener(SafeRedirectHandler())
    with opener.open(request, timeout=25) as response:
        feed = response.read(2 * 1024 * 1024)
    root = ET.fromstring(feed)

    terms = [
        word.lower().strip(".,:;()[]{}-/")
        for word in (framework_name or "").split()
        if len(word.strip(".,:;()[]{}-/")) >= 3
        and word.lower().strip(".,:;()[]{}-/") not in SEARCH_STOPWORDS
    ]
    results = []
    seen = set()
    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        candidate_url = (item.findtext("link") or "").strip()
        if not title or not candidate_url:
            continue
        searchable = (title + " " + candidate_url).lower()
        term_hits = sum(1 for term in terms if term in searchable)
        minimum_matches = 1 if len(terms) <= 2 else 2
        if term_hits < minimum_matches:
            continue
        try:
            validate_public_url(candidate_url)
        except Exception:
            continue
        if official_only and not is_official(candidate_url):
            continue
        if candidate_url in seen:
            continue
        seen.add(candidate_url)
        results.append({
            "title": title,
            "url": candidate_url,
            "source_type": "official_candidate" if official_only else "public_candidate",
        })
        if len(results) >= MAX_RESULTS:
            break
    return results


def retrieve_official_source(source):
    """Retrieve a discovered page and its relevant linked publications."""
    retrieved = retrieve_user_url(source["url"])
    if source.get("title"):
        retrieved["title"] = source["title"]
    return retrieved


async def research_prompt_sources(prompt_text, edition=""):
    """Discover candidate source publications for an analyst's description."""
    query = (prompt_text or "").strip()
    if len(query) < 5:
        raise ValueError("Describe the framework or control domain in the prompt.")
    result = await research_framework(query, edition, official_only=False)
    result.setdefault("warnings", []).append(
        "Prompt discovery can include public-web sources. Verify publisher authority, edition and completeness before approving extracted requirements."
    )
    return result


async def research_framework(framework_name, edition="", official_only=True):
    if not framework_name or not framework_name.strip():
        raise ValueError("Framework name is required.")

    candidates = await asyncio.to_thread(
        search_official_sources,
        framework_name.strip(),
        (edition or "").strip(),
        official_only,
    )
    if not candidates:
        return {
            "status": "no_sources_found",
            "sources": [],
            "source_text": "",
            "warnings": [
                "No suitable source publications were found. Provide an official source URL or upload an authorized document."
            ],
            "failed_sources": [],
        }

    retrieved = []
    failures = []
    for candidate in candidates[:MAX_RETRIEVALS]:
        try:
            source = await asyncio.to_thread(retrieve_official_source, candidate)
            retrieved.append(source)
        except Exception as exc:
            logger.warning(
                "Discovered framework source retrieval failed | host=%s | error=%s",
                urlparse(candidate["url"]).hostname,
                type(exc).__name__,
            )
            failures.append({
                "title": candidate["title"],
                "url": candidate["url"],
                "reason": f"{type(exc).__name__}: {str(exc)[:240]}",
            })

    source_parts = []
    all_sources = []
    all_failures = []
    total_chars = 0
    for item in retrieved:
        source_parts.append(item.get("text", ""))
        total_chars += len(item.get("text", ""))
        all_sources.extend(item.get("sources", []))
        all_failures.extend(item.get("failed_sources", []))
    source_text = "\n\n--- NEXT DISCOVERED PUBLICATION ---\n\n".join(source_parts)[:MAX_TEXT_LENGTH]

    warnings = []
    if all_failures:
        warnings.append(f"{len(all_failures)} linked publication(s) could not be retrieved.")
    if total_chars > MAX_TEXT_LENGTH:
        warnings.append("The discovered source bundle exceeded the processing limit and was truncated.")
    if failures:
        warnings.append(f"{len(failures)} discovered source(s) could not be retrieved.")
    if retrieved:
        warnings.append(
            "Retrieved text does not prove complete framework coverage. Verify the edition, source authority and completeness before approving requirements."
        )
    else:
        warnings.append(
            "No discovered source could be read. Provide another accessible publication URL or upload an authorized document."
        )
    if not official_only and retrieved:
        warnings.append(
            "Public-web discovery was used; source authority and completeness require analyst verification."
        )

    return {
        "status": "sources_retrieved" if retrieved else "retrieval_failed",
        "sources": all_sources or [
            {key: item[key] for key in ("title", "url", "characters_retrieved")}
            for item in retrieved
        ],
        "source_text": source_text,
        "warnings": warnings,
        "failed_sources": failures + all_failures,
    }
