#!/usr/bin/env python3
"""Offline tests for scrape_railway_stats.py's page parsing (no network).

    python3 scrapers/test_scrape_railway_stats.py
"""
import pathlib
import sys
import unittest
from datetime import date

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import scrape_railway_stats as rs  # noqa: E402

# Trimmed from the live page's server-rendered state.
PAGE = ('...l:$R[14]={stats:$R[15]={totalUsers:5173047,totalProjects:9913830,'
        'totalServices:18203800,totalDeploymentsLastMonth:285651782,'
        'totalLogsLastMonth:1007991016130,totalRequestsLastMonth:372401781618}},ssr:!0}...')


class ParseTest(unittest.TestCase):
    def test_parses_all_five(self):
        self.assertEqual(rs.parse_stats(PAGE), {
            "totalUsers": 5173047,
            "totalServices": 18203800,
            "totalDeploymentsLastMonth": 285651782,
            "totalRequestsLastMonth": 372401781618,
            "totalLogsLastMonth": 1007991016130,
        })

    def test_parses_json_form(self):
        page = PAGE.replace("totalUsers:5173047", '"totalUsers":"5173047"')
        self.assertEqual(rs.parse_stats(page)["totalUsers"], 5173047)

    def test_missing_key_exits(self):
        with self.assertRaises(SystemExit):
            rs.parse_stats(PAGE.replace("totalLogsLastMonth", "x"))

    def test_row_matches_header_order_and_units(self):
        row = rs.data_row(date(2026, 12, 13), rs.parse_stats(PAGE))
        self.assertEqual(row, ["2026-12-13", "=5173047/10^6", "=18203800/10^6",
                               "=285651782/10^6", "=372401781618/10^9",
                               "=1007991016130/10^12"])


if __name__ == "__main__":
    unittest.main()
