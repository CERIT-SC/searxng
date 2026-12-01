# SPDX-License-Identifier: AGPL-3.0-or-later
"""`PubMed Central`_ (PMC) is a free full-text archive of biomedical and life
sciences literature.  This engine searches PMC and links directly to the
plain-text articles in the `PMC Article Datasets on AWS`_.

Only articles available for automated retrieval are returned.  The main link
is the PMC article page, with TXT, XML and PDF links to the article's S3
artifacts.  A non-manuscript version is preferred when multiple versions are
available.  The ``Supplements and figures`` section links directly to the files in
the article's ``media_urls`` metadata.  The license comes from the selected
version's metadata.  Abstract, journal and publication type come from PubMed
when the article has a PMID.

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

from urllib.parse import urlencode

from lxml import etree

from searx.engines import pubmed
from searx.network import Request, SXNG_Response, get, multi_requests
from searx.result_types import EngineResults
from searx.utils import extract_text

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
    term = f"({query}) AND (open_access[filter] OR author_manuscript[filter]) " "NOT pmc embargo[filter]"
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
    pmcids = [f"PMC{uid}" for uid in search_result.get("idlist", [])]
    if not pmcids:
        return res

    versions = _discover_versions(pmcids)
    metadata = _get_metadata(version for items in versions.values() for version in items)
    if not metadata:
        return res

    articles, abstracts = _get_pubmed_articles(metadata)

    for pmcid in pmcids:
        items = [metadata[version] for version in versions.get(pmcid, []) if version in metadata]
        if not items:
            continue

        item = _select_version(items)
        text_url = _https_url(item.get("text_url", ""))
        if not text_url:
            continue

        article = articles.get(pmcid)
        pmc_url = f"https://pmc.ncbi.nlm.nih.gov/articles/{pmcid}/"
        res.add(
            res.types.Paper(
                url=pmc_url,
                title=(article.title if article else "") or item.get("title", ""),
                abstract=abstracts.get(pmcid, ""),
                journal=article.journal if article else "",
                issn=article.issn if article else [],
                authors=article.authors if article else [],
                doi=(article.doi if article else "") or item.get("doi", ""),
                license=item.get("license_code") or "",
                pmid=str(item.get("pmid") or ""),
                pmcid=pmcid,
                media_urls=[_https_url(url) for url in item.get("media_urls", [])],
                txt_url=text_url,
                xml_url=_https_url(item.get("xml_url") or ""),
                pdf_url=_https_url(item.get("pdf_url") or ""),
                type=article.type if article else "",
                publishedDate=article.publishedDate if article else None,
            )
        )

    return res


def _select_version(items: list[dict[str, t.Any]]) -> dict[str, t.Any]:
    """Return one version per PMCID, preferring published articles over manuscripts."""
    published = [item for item in items if not item.get("is_manuscript")]
    return max(published or items, key=lambda item: int(item["version"]))


def _discover_versions(pmcids: list[str]) -> dict[str, list[str]]:
    """Find article versions in S3; version 1 is not always available."""
    list_urls = {
        pmcid: f"{s3_url}/?{urlencode({'list-type': '2', 'prefix': f'{pmcid}.', 'delimiter': '/'})}" for pmcid in pmcids
    }
    responses = _get_many(list(list_urls.values()))
    versions: dict[str, list[str]] = {}

    for pmcid, url in list_urls.items():
        if url not in responses:
            continue
        root = etree.XML(responses[url].content)
        prefixes = root.xpath("//*[local-name()='CommonPrefixes']/*[local-name()='Prefix']/text()")
        versions[pmcid] = sorted(
            (
                prefix.strip("/")
                for prefix in prefixes
                if prefix.startswith(f"{pmcid}.") and prefix.strip("/").rsplit(".", 1)[-1].isdigit()
            ),
            key=lambda version: int(version.rsplit(".", 1)[1]),
        )

    return versions


def _get_metadata(versions: t.Iterable[str]) -> dict[str, dict[str, t.Any]]:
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
    responses = multi_requests([Request.get(url) for url in urls])
    return {
        url: response
        for url, response in zip(urls, responses, strict=True)
        if not isinstance(response, Exception) and response.ok
    }


def _get_pubmed_articles(
    metadata: dict[str, dict[str, t.Any]],
) -> tuple[dict[str, t.Any], dict[str, str]]:
    pmids = list(dict.fromkeys(str(item["pmid"]) for item in metadata.values() if item.get("pmid")))
    if not pmids:
        return {}, {}

    args = {"db": "pubmed", "id": ",".join(pmids), "retmode": "xml"}
    if api_key:
        args["api_key"] = api_key
    efetch_resp = get(f"{eutils_api}/efetch.fcgi?{urlencode(args)}")
    efetch_xml = etree.XML(efetch_resp.content)
    abstracts = {}
    for article_xml in efetch_xml.xpath("//PubmedArticle"):
        pmcid = article_xml.findtext("./PubmedData/ArticleIdList/ArticleId[@IdType='pmc']") or ""
        if pmcid:
            sections = []
            for element in article_xml.xpath("./MedlineCitation/Article/Abstract/AbstractText"):
                section = extract_text(element) or ""
                if section:
                    label = element.get("Label")
                    sections.append(f"{label}: {section}" if label else section)
            abstracts[pmcid] = " ".join(sections)

    articles = {article.pmcid: article for article in pubmed.response(efetch_resp) if article.pmcid}
    return articles, abstracts


def _https_url(url: str) -> str:
    if not url.startswith(s3_prefix):
        return ""
    return f"{s3_url}/{url[len(s3_prefix):]}"
