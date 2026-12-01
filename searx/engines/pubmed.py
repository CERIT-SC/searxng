# SPDX-License-Identifier: AGPL-3.0-or-later
"""PubMed_ comprises more than 39 million citations for biomedical literature
from MEDLINE, life science journals, and online books. Citations may include
links to full text content from PubMed Central and publisher web sites.

.. _PubMed: https://pubmed.ncbi.nlm.nih.gov/

Configuration
=============

.. code:: yaml

   - name: pubmed
     engine: pubmed
     shortcut: pub
     api_key: ""  # optional NCBI API key

Implementations
===============

"""

import typing as t

from datetime import datetime
from urllib.parse import urlencode

from lxml import etree

from searx.result_types import EngineResults
from searx.network import get
from searx.utils import (
    eval_xpath_getindex,
    eval_xpath_list,
    extract_text,
    ElementType,
)

if t.TYPE_CHECKING:
    from searx.extended_types import SXNG_Response
    from searx.search.processors import OnlineParams


about = {
    "website": "https://www.ncbi.nlm.nih.gov/pubmed/",
    "wikidata_id": "Q1540899",
    "official_api_documentation": {
        "url": "https://www.ncbi.nlm.nih.gov/home/develop/api/",
        "comment": "More info on api: https://www.ncbi.nlm.nih.gov/books/NBK25501/",
    },
    "use_official_api": True,
    "require_api_key": False,
    "results": "XML",
}

categories = ["science", "scientific publications"]

eutils_api = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"

# engine dependent config
paging = True
page_size = 50
pubmed_url = "https://www.ncbi.nlm.nih.gov/pubmed/"
api_key: str = ""
"""Optional NCBI API key used for E-utilities requests."""


def request(query: str, params: "OnlineParams") -> None:

    args = {
        "db": "pubmed",
        "term": query,
        "retstart": (params["pageno"] - 1) * page_size,
        "retmax": page_size,
        "sort": "relevance",
    }
    if api_key:
        args["api_key"] = api_key
    esearch_url = f"{eutils_api}/esearch.fcgi?{urlencode(args)}"
    # DTD: https://eutils.ncbi.nlm.nih.gov/eutils/dtd/20060628/esearch.dtd
    esearch_resp: "SXNG_Response" = get(esearch_url, timeout=3)
    pmids_results = etree.XML(esearch_resp.content)
    pmids: list[str] = [i.text for i in pmids_results.xpath("//eSearchResult/IdList/Id")]
    if not pmids:
        params["url"] = None
        return

    # send efetch request with the IDs from esearch response
    args = {
        "db": "pubmed",
        "retmode": "xml",
        "id": ",".join(pmids),
    }
    if api_key:
        args["api_key"] = api_key
    efetch_url = f"{eutils_api}/efetch.fcgi?{urlencode(args)}"
    params["url"] = efetch_url


def _field_txt(xml: ElementType, xpath_str: str) -> str:
    elem = eval_xpath_getindex(xml, xpath_str, 0, default="")
    return extract_text(elem, allow_none=True) or ""


def _get_abstract_text(xml: ElementType, xpath_str: str) -> str:
    sections: list[str] = []
    for abstract_element in eval_xpath_list(xml, xpath_str):
        section = extract_text(abstract_element) or ""
        if not section:
            continue
        label = abstract_element.get("Label")
        sections.append(f"{label}: {section}" if label else section)
    return " ".join(sections)


def response(resp: "SXNG_Response") -> EngineResults:  # pylint: disable=too-many-locals

    # DTD: https://dtd.nlm.nih.gov/ncbi/pubmed/out/pubmed_250101.dtd

    # parse efetch response
    efetch_xml = etree.XML(resp.content)
    res = EngineResults()

    for pubmed_article in eval_xpath_list(efetch_xml, "//PubmedArticle"):

        medline_citation: ElementType = eval_xpath_getindex(pubmed_article, "./MedlineCitation", 0)
        pubmed_data: ElementType | None = eval_xpath_getindex(pubmed_article, "./PubmedData", 0, default=None)

        title = _field_txt(medline_citation, ".//Article/ArticleTitle")
        pmid: str = eval_xpath_getindex(medline_citation, ".//PMID", 0).text
        url: str = pubmed_url + pmid
        abstract = _get_abstract_text(medline_citation, "./Article/Abstract/AbstractText")
        doi = _field_txt(medline_citation, ".//ELocationID[@EIdType='doi']/text()")
        journal = _field_txt(medline_citation, "./Article/Journal/Title/text()")
        issn = _field_txt(medline_citation, "./Article/Journal/ISSN/text()")
        pmcid = ""
        if pubmed_data is not None:
            pmcid = _field_txt(pubmed_data, "./ArticleIdList/ArticleId[@IdType='pmc']/text()")
        publication_types = ", ".join(
            extract_text(element) or ""
            for element in eval_xpath_list(medline_citation, "./Article/PublicationTypeList/PublicationType")
        )

        authors: list[str] = []

        for author in eval_xpath_list(medline_citation, "./Article/AuthorList/Author"):
            f = eval_xpath_getindex(author, "./ForeName", 0, default=None)
            l = eval_xpath_getindex(author, "./LastName", 0, default=None)
            author_name = f"{f.text if f is not None else ''} {l.text if l is not None else ''}".strip()
            if author_name:
                authors.append(author_name)

        pub_date = None
        article_date = eval_xpath_getindex(medline_citation, "./Article/ArticleDate", 0, default=None)
        if article_date is not None:
            year = eval_xpath_getindex(article_date, "./Year", 0)
            month = eval_xpath_getindex(article_date, "./Month", 0)
            day = eval_xpath_getindex(article_date, "./Day", 0)
            try:
                pub_date = datetime(year=int(year.text), month=int(month.text), day=int(day.text))
            except ValueError:
                pass

        res.add(
            res.types.Paper(
                url=url,
                title=title,
                abstract=abstract,
                journal=journal,
                issn=[issn] if issn else [],
                authors=authors,
                doi=doi,
                pmid=pmid,
                pmcid=pmcid,
                type=publication_types,
                publishedDate=pub_date,
            )
        )
    return res
