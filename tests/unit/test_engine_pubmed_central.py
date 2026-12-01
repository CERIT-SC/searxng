# SPDX-License-Identifier: AGPL-3.0-or-later
# pylint: disable=missing-module-docstring,missing-class-docstring

from datetime import datetime
from urllib.parse import parse_qs, urlparse

import mock
from flask import render_template

from searx.engines import pubmed_central
from searx.result_types.paper import Paper
from tests import SearxTestCase


class PubMedCentralEngineTests(SearxTestCase):
    def test_complete_abstract(self):
        background = " ".join(f"Sentence {index} provides additional background detail." for index in range(60))
        background += " The complete abstract ends here."
        efetch_xml = f"""
            <PubmedArticleSet>
              <PubmedArticle>
                <MedlineCitation>
                  <PMID>123</PMID>
                  <Article>
                    <Journal><Title>Journal</Title><ISSN>1234-5678</ISSN></Journal>
                    <ArticleTitle>Article title</ArticleTitle>
                    <Abstract>
                      <AbstractText Label="BACKGROUND">{background}</AbstractText>
                      <AbstractText Label="SUMMARY">A labelled summary.</AbstractText>
                    </Abstract>
                    <PublicationTypeList><PublicationType>Journal Article</PublicationType></PublicationTypeList>
                    <ArticleDate><Year>2023</Year><Month>02</Month><Day>01</Day></ArticleDate>
                  </Article>
                </MedlineCitation>
                <PubmedData>
                  <ArticleIdList><ArticleId IdType="pmc">PMC12503546</ArticleId></ArticleIdList>
                </PubmedData>
              </PubmedArticle>
            </PubmedArticleSet>
            """
        search_resp = mock.Mock()
        search_resp.json.return_value = {"esearchresult": {"idlist": ["12503546"]}}
        metadata = {
            "PMC12503546.1": {
                "version": 1,
                "pmid": 123,
                "title": "Article title",
                "doi": "10.1000/test",
                "license_code": "CC BY",
                "text_url": "s3://pmc-oa-opendata/PMC12503546.1/PMC12503546.1.txt?md5=text",
                "media_urls": [
                    "s3://pmc-oa-opendata/PMC12503546.1/supplement.xlsx?md5=0123456789abcdef0123456789abcdef"
                ],
                "is_manuscript": False,
            }
        }

        with (
            mock.patch.object(pubmed_central, "_discover_versions", return_value={"PMC12503546": ["PMC12503546.1"]}),
            mock.patch.object(pubmed_central, "_get_metadata", return_value=metadata),
            mock.patch.object(pubmed_central, "get", return_value=mock.Mock(content=efetch_xml.encode())),
        ):
            results = pubmed_central.response(search_resp)

        self.assertEqual(len(results), 1)
        paper = results[0]
        expected = f"BACKGROUND: {background} SUMMARY: A labelled summary."
        self.assertGreater(len(expected), 500)
        self.assertEqual(paper.abstract, expected)
        self.assertTrue(paper.abstract.endswith("SUMMARY: A labelled summary."))
        self.assertEqual(paper.content, "")
        self.assertEqual(paper.pmid, "123")
        self.assertEqual(paper.issn, ["1234-5678"])
        self.assertEqual(paper.journal, "Journal")
        self.assertEqual(paper.license, "CC BY")
        self.assertEqual(paper.type, "Journal Article")
        self.assertEqual(paper.publishedDate, datetime(2023, 2, 1))
        self.assertEqual(
            paper.media_urls,
            [f"{pubmed_central.s3_url}/PMC12503546.1/supplement.xlsx" "?md5=0123456789abcdef0123456789abcdef"],
        )

    def test_media_download_links(self):
        media_urls = [
            f"{pubmed_central.s3_url}/PMC10009416.1/NPR2-43-85-g001.jpg",
            f"{pubmed_central.s3_url}/PMC10009416.1/NPR2-43-85-s001.xlsx",
        ]
        paper = Paper(
            url="https://pmc.ncbi.nlm.nih.gov/articles/PMC10009416/",
            title="Example article",
            media_urls=media_urls,
        )
        with self.app.test_request_context("/"):
            self.app.preprocess_request()
            html = render_template(
                "simple/result_templates/paper.html",
                result=paper,
                favicons={},
                image_proxify=lambda url: url,
                favicon_resolver="",
                results_on_new_tab=False,
                cache_url="",
                get_pretty_url=lambda url: [],
            )
        self.assertIn("<summary>Supplements and figures (2)</summary>", html)
        self.assertIn("<details>", html)
        self.assertNotIn("open>", html)
        for url in media_urls:
            self.assertIn(f'href="{url}"', html)
            filename = url.rsplit("/", 1)[-1]
            self.assertIn(f">{filename}</a>", html)

    @mock.patch.object(pubmed_central, "get")
    def test_eutils_requests_include_api_key(self, get_mock):
        get_mock.return_value = mock.Mock(content=b"<PubmedArticleSet />")
        params = {"pageno": 1}

        with mock.patch.object(pubmed_central, "api_key", "test key"):
            pubmed_central.request("cancer", params)  # pyright: ignore[reportArgumentType]
            pubmed_central._get_pubmed_articles({"PMC123.1": {"pmid": 123}})

        esearch_query = parse_qs(urlparse(params["url"]).query)
        efetch_query = parse_qs(urlparse(get_mock.call_args.args[0]).query)
        self.assertEqual(esearch_query["api_key"], ["test key"])
        self.assertEqual(efetch_query["api_key"], ["test key"])
