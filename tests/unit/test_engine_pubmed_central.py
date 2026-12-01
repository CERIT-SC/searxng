# SPDX-License-Identifier: AGPL-3.0-or-later
# pylint: disable=missing-module-docstring,missing-class-docstring

from datetime import datetime

import mock

from searx.engines import pubmed_central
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
                "text_url": "s3://pmc-oa-opendata/PMC12503546.1/PMC12503546.1.txt?md5=text",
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
        self.assertEqual(paper.type, "Journal Article")
        self.assertEqual(paper.publishedDate, datetime(2023, 2, 1))
