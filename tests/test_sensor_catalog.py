import unittest

from axlewatch.sensor_catalog import (
    AxleCatalog,
    AxleSensor,
    CatalogError,
    catalog_summary,
    sensors_for_train,
    validate_sensor_revisions,
)


class TestSensorCatalog(unittest.TestCase):
    def test_catalog_orders_targets(self):
        catalog = AxleCatalog.from_mapping({"K58/ax3": 4, "K27/ax1": 4})
        self.assertEqual(catalog.targets, ("K27/ax1", "K58/ax3"))

    def test_exact_sensor_revision_is_required(self):
        catalog = AxleCatalog.from_mapping({"K27/ax1": 4})
        self.assertTrue(catalog.accepts("K27/ax1", 4))
        self.assertFalse(catalog.accepts("K27/ax1", 3))

    def test_duplicate_target_is_rejected(self):
        with self.assertRaises(CatalogError):
            AxleCatalog([
                AxleSensor("K27", "ax1", 4),
                AxleSensor("K27", "ax1", 5),
            ])

    def test_missing_target_is_reported(self):
        catalog = AxleCatalog.from_mapping({"K27/ax1": 4})
        with self.assertRaises(CatalogError):
            catalog.require_targets(("K27/ax1", "K41/ax2"))

    def test_stale_revision_validation_is_specific(self):
        catalog = AxleCatalog.from_mapping({"K27/ax1": 4, "K41/ax2": 4})
        problems = validate_sensor_revisions(
            catalog, {"K27/ax1": 4, "K41/ax2": 3}
        )
        self.assertEqual(problems, ("stale-sensor:K41/ax2",))

    def test_summary_counts_trains(self):
        catalog = AxleCatalog.from_mapping({"K27/ax1": 4, "K41/ax2": 4})
        summary = catalog_summary(catalog)
        self.assertEqual(summary["train_count"], 2)
        self.assertEqual(summary["target_count"], 2)

    def test_train_filter_keeps_axles_separate(self):
        catalog = AxleCatalog.from_mapping({"K27/ax1": 4, "K27/ax2": 4, "K41/ax2": 4})
        self.assertEqual(len(sensors_for_train(catalog, "K27")), 2)
