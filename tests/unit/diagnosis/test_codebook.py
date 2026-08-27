import unittest

from diagnosis.codebook import load_codebook


class CodebookContractTests(unittest.TestCase):
    def test_v0_1_contains_required_channels_and_anchor_fields(self):
        codebook = load_codebook("0.1")

        self.assertEqual(codebook.version, "0.1")
        self.assertEqual(codebook.score_policy, "disabled_until_calibrated")
        self.assertEqual(
            {dimension.channel for dimension in codebook.dimensions},
            {"comprehension", "experience", "guardrail"},
        )
        self.assertGreaterEqual(len(codebook.dimensions), 6)

        for dimension in codebook.dimensions:
            self.assertTrue(dimension.operational_definition)
            self.assertTrue(dimension.positive_examples)
            self.assertTrue(dimension.boundary_examples)
            self.assertTrue(dimension.negative_examples)
            self.assertTrue(dimension.observable_evidence)
            self.assertTrue(dimension.cannot_infer)
            self.assertTrue(dimension.applicable_genres)
            self.assertTrue(dimension.failure_conditions)
            self.assertTrue(dimension.distinguish_from_nearby_labels)


if __name__ == "__main__":
    unittest.main()
