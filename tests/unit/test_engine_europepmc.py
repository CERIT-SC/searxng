# SPDX-License-Identifier: AGPL-3.0-or-later
# pylint: disable=missing-module-docstring,missing-class-docstring

import mock

from searx.engines import europepmc
from tests import SearxTestCase


class EuropePMCEngineTests(SearxTestCase):
    def test_pmid(self):
        response = mock.Mock()
        response.json.return_value = {
            "resultList": {
                "result": [
                    {"source": "MED", "id": "17299597", "pmid": "17299597", "title": "Native PMID"},
                    {"source": "MED", "id": "17299598", "title": "MED identifier fallback"},
                    {"source": "PPR", "id": "PPR12345", "title": "Preprint"},
                ]
            }
        }

        results = europepmc.response(response)

        self.assertEqual([paper.pmid for paper in results], ["17299597", "17299598", ""])
