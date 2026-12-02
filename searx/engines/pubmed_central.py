# SPDX-License-Identifier: AGPL-3.0-or-later
"""`PubMed Central`_ (PMC) is a free full-text archive of biomedical and life
sciences literature.  This engine searches PMC and links directly to the
plain-text articles in the `PMC Article Datasets on AWS`_.

Only articles available for automated retrieval are returned.  The main link
is the PMC article page, with TXT, XML and PDF links to the article's S3
artifacts.  A non-manuscript version is preferred when multiple versions are
available.  The ``Supplements and figures`` section links directly to the files in
the article's ``media_urls`` metadata.  The license comes from the selected
version's metadata.  Abstract, journal and publication type come from PMC's
JATS XML.

.. _PubMed Central: https://pmc.ncbi.nlm.nih.gov/
.. _PMC Article Datasets on AWS: https://pmc.ncbi.nlm.nih.gov/tools/pmcaws/

Configuration
=============

.. code:: yaml

   - name: pubmed central
     engine: pubmed_central
     shortcut: pmc
     timeout: 10.0
     api_key: ""  # optional NCBI API key

Implementations
===============
"""

import typing as t

from datetime import datetime
from urllib.parse import urlencode

from lxml import etree

from searx.network import Request, SXNG_Response, get, multi_requests
from searx.result_types import EngineResults
from searx.utils import ElementType, extract_text

if t.TYPE_CHECKING:
    from searx.search.processors import OnlineParams


about = {
    "website": "https://pmc.ncbi.nlm.nih.gov/",
    "wikidata_id": "Q229883",
    "official_api_documentation": {
        "url": "https://www.ncbi.nlm.nih.gov/books/NBK25501/",
        "comment": "Article files: https://pmc.ncbi.nlm.nih.gov/tools/pmcaws/",
    },
    "use_official_api": True,
    "require_api_key": False,
    "results": "JSON",
}

categories = ["science", "scientific publications"]
paging = True
page_size = 50
api_key: str = ""
"""Optional NCBI API key used for E-utilities requests."""

eutils_api = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
s3_url = "https://pmc-oa-opendata.s3.amazonaws.com"
s3_prefix = "s3://pmc-oa-opendata/"


def request(query: str, params: "OnlineParams") -> None:
    term = query
    args = {
        "db": "pmc",
        "term": term,
        "retmode": "json",
        "retstart": (params["pageno"] - 1) * page_size,
        "retmax": page_size,
        "sort": "relevance",
    }
    if api_key:
        args["api_key"] = api_key
    params["url"] = f"{eutils_api}/esearch.fcgi?{urlencode(args)}"


def response(resp: SXNG_Response) -> EngineResults:
    res = EngineResults()
    search_result = resp.json().get("esearchresult", {})

    pmcids_without_prefix = search_result.get("idlist", [])
    if not pmcids_without_prefix:
        return res
    pmcids_with_prefix = [f"PMC{pmcid}" for pmcid in pmcids_without_prefix]

    s3_article_versions = _discover_s3_article_versions(pmcids_with_prefix)
    s3_metadata = _get_s3_metadata(version for items in s3_article_versions.values() for version in items)
    eutils_metadata = _get_eutils_metadata(pmcids_without_prefix)


    for pmcid_with_prefix in pmcids_with_prefix:
        s3_items = [s3_metadata[version] for version in s3_article_versions.get(pmcid_with_prefix, []) if version in s3_metadata]
        if not s3_items:
            continue

        s3_item = _select_article_version_in_s3(s3_items)

        eutils_item = eutils_metadata.get(pmcid_with_prefix, {})
        pmc_url = f"https://pmc.ncbi.nlm.nih.gov/articles/{pmcid_with_prefix}/"
        res.add(
            res.types.Paper(
                url=pmc_url,
                title=eutils_item.get("title") or s3_item.get("title", ""),
                abstract=eutils_item.get("abstract", ""),
                journal=eutils_item.get("journal", ""),
                issn=eutils_item.get("issn", []),
                authors=eutils_item.get("authors", []),
                doi=eutils_item.get("doi") or s3_item.get("doi", ""),
                license=s3_item.get("license_code") or "",
                pmid=str(eutils_item.get("pmid") or s3_item.get("pmid") or ""),
                pmcid=pmcid_with_prefix,
                media_urls=[_https_url(url) for url in s3_item.get("media_urls", [])],
                txt_url=_https_url(s3_item.get("text_url", "")),
                xml_url=_https_url(s3_item.get("xml_url", "")),
                pdf_url=_https_url(s3_item.get("pdf_url", "")),
                type=eutils_item.get("type", ""),
                publishedDate=eutils_item.get("publishedDate"),
            )
        )

    return res


def _select_article_version_in_s3(items: list[dict[str, t.Any]]) -> dict[str, t.Any]:
    """Return one version per PMCID, preferring published articles over manuscripts."""
    return max(items, key=lambda item: (not item.get("is_manuscript"), int(item["version"])))


def _discover_s3_article_versions(pmcids: list[str]) -> dict[str, list[str]]:
    """Find article versions in S3; version 1 is not always available."""
    urls = {
        pmcid: f"{s3_url}/?{urlencode({'list-type': '2', 'prefix': f'{pmcid}.', 'delimiter': '/'})}" for pmcid in pmcids
    }
    responses = _get_many(list(urls.values()))
    versions: dict[str, list[str]] = {}

    for pmcid, url in urls.items():
        if url not in responses:
            continue
        root = etree.XML(responses[url].content)
        prefixes = root.xpath("//*[local-name()='CommonPrefixes']/*[local-name()='Prefix']/text()")
        versions[pmcid] = [
            prefix.strip("/")
            for prefix in prefixes
            if prefix.startswith(f"{pmcid}.") and prefix.strip("/").rsplit(".", 1)[-1].isdigit()
        ]

    return versions


def _get_s3_metadata(versions: t.Iterable[str]) -> dict[str, dict[str, t.Any]]:
    """Get metadata for each version from S3."""
    urls = {version: f"{s3_url}/metadata/{version}.json" for version in versions}
    responses = _get_many(list(urls.values()))
    metadata = {}
    for version, url in urls.items():
        if url not in responses:
            continue
        item = responses[url].json()
        if item.get("text_url"):
            metadata[version] = item
    return metadata


def _get_many(urls: list[str]) -> dict[str, SXNG_Response]:
    """Perform multiple requests in parallel and return a mapping of URL to response."""
    responses = multi_requests([Request.get(url) for url in urls])
    return {
        url: response
        for url, response in zip(urls, responses, strict=True)
        if not isinstance(response, Exception) and response.ok
    }


def _get_eutils_metadata(pmcids_without_prefix: t.Iterable[str]) -> dict[str, dict[str, t.Any]]:
    """Get article metadata directly from PMC's JATS XML, keyed by PMCID."""
    args = {"db": "pmc", "id": ",".join(pmcids_without_prefix), "retmode": "xml"}
    if api_key:
        args["api_key"] = api_key
    efetch_resp = get(f"{eutils_api}/efetch.fcgi?{urlencode(args)}")
    articles = {}

    for article_xml in etree.XML(efetch_resp.content).xpath("/pmc-articleset/article"):
        article_meta = article_xml.find("./front/article-meta")
        if article_meta is None:
            continue
        pmcid = article_meta.findtext("./article-id[@pub-id-type='pmcid']") or ""
        if not pmcid:
            continue

        published_date = None
        date_xml = article_meta.find("./pub-date[@pub-type='epub']")
        if date_xml is None:
            date_xml = article_meta.find("./pub-date")
        if date_xml is not None:
            try:
                published_date = datetime(
                    int(date_xml.findtext("year", "")),
                    int(date_xml.findtext("month", "1")),
                    int(date_xml.findtext("day", "1")),
                )
            except ValueError:
                pass

        authors = []
        for name in article_meta.xpath("./contrib-group/contrib[@contrib-type='author']/name"):
            author = " ".join(part for part in (name.findtext("given-names"), name.findtext("surname")) if part)
            if author:
                authors.append(author)

        articles[pmcid] = {
            "title": extract_text(article_meta.find("./title-group/article-title"), allow_none=True) or "",
            "abstract": _get_abstract(article_meta),
            "journal": extract_text(
                article_xml.find("./front/journal-meta/journal-title-group/journal-title"), allow_none=True
            )
            or "",
            "issn": article_xml.xpath("./front/journal-meta/issn/text()"),
            "authors": authors,
            "doi": article_meta.findtext("./article-id[@pub-id-type='doi']") or "",
            "pmid": article_meta.findtext("./article-id[@pub-id-type='pmid']") or "",
            "type": article_meta.findtext("./article-categories/subj-group/subject")
            or article_xml.get("article-type", ""),
            "publishedDate": published_date,
        }

    return articles


def _get_abstract(article_meta: ElementType) -> str:
    parts = []
    for abstract in article_meta.findall("abstract"):
        for element in abstract.xpath("./p | ./sec"):
            label = ""
            paragraphs = [element]
            if element.tag == "sec":
                label = extract_text(element.find("title"), allow_none=True) or ""
                paragraphs = element.xpath(".//p")
            text = " ".join(filter(None, (extract_text(p, allow_none=True) for p in paragraphs)))
            if text:
                parts.append(f"{label}: {text}" if label else text)
    return " ".join(parts)


def _https_url(url: str) -> str:
    """Convert S3 URL to HTTPS URL."""
    if not url.startswith(s3_prefix):
        return ""
    return f"{s3_url}/{url[len(s3_prefix):]}"
