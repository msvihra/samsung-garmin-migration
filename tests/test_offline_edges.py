"""Synthetic GPS checks for the offline inventory."""
import json
from pathlib import Path
import tempfile
import unittest

from fixtures import HEADER, write
from garmin_migration.inventory import inventory


class RouteTests(unittest.TestCase):
    def route_issues(self, samples):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            table = write(root / "table.csv", HEADER +
                          "id,mtb,2025-01-05T00:00:00Z,,1000,route.json,,\n")
            route = write(root / "route.json", json.dumps(samples))
            return inventory([table, route]).issues

    def test_coordinates_must_belong_to_the_same_sample(self):
        issues = self.route_issues([{"latitude": 1}, {"longitude": 2}])
        self.assertEqual(issues["route missing coordinates"], 1)

    def test_only_complete_points_count_for_route_density(self):
        point = {"latitude": 0, "longitude": 0}
        partial = {"latitude": None, "longitude": 1}
        issues = self.route_issues([point, partial])
        self.assertEqual(issues["sparse GPS files"], 1)
        self.assertEqual(issues["route missing coordinates"], 0)
        issues = self.route_issues([point, {"latitude": 0, "longitude": 1}])
        self.assertEqual(issues["sparse GPS files"], 0)
        self.assertEqual(issues["route missing coordinates"], 0)
