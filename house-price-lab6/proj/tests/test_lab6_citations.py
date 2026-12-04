"""Offline unit tests for Lab 6 grounding and citation validation."""
import importlib.util
import pathlib
import unittest

RAG_PATH = pathlib.Path(__file__).resolve().parents[1] / "forecast-service" / "app" / "rag.py"
SPEC = importlib.util.spec_from_file_location("lab6_rag", RAG_PATH)
RAG = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(RAG)


class CitationValidationTests(unittest.TestCase):
    def test_accepts_valid_citations(self):
        self.assertTrue(RAG.valid_citations("Площа житла важлива [1]. Якість описана [2].", 2))

    def test_rejects_out_of_range_citation(self):
        self.assertFalse(RAG.valid_citations("Якість описана [3].", 2))

    def test_rejects_missing_citation(self):
        self.assertFalse(RAG.valid_citations("Площа житла має значення.", 2))

    def test_rejects_malformed_citation(self):
        self.assertFalse(RAG.valid_citations("Площа житла [x].", 2))

    def test_accepts_explicit_refusal(self):
        self.assertTrue(RAG.valid_citations(RAG.REFUSAL, 0))

    def test_prompt_contains_only_real_lab5_features_and_source_ids(self):
        features = {
            "gr_liv_area": 1938,
            "total_bsmt_sf": 1000,
            "garage_area": 500,
            "year_built": 2005,
            "overall_qual": 8,
            "ms_zoning": "RL",
        }
        passages = [
            {
                "source": "lab6-feature-notes",
                "section": "OverallQual",
                "content": "Overall material and finish quality is rated from 1 to 10.",
            }
        ]
        messages = RAG.make_messages(features, 225000.0, passages)
        prompt = messages[1]["content"]
        self.assertIn("[1] (lab6-feature-notes, OverallQual)", prompt)
        self.assertIn('"ms_zoning": "RL"', prompt)
        self.assertIn("225000.00 USD", prompt)
        self.assertNotIn("neighborhood", prompt.lower())


if __name__ == "__main__":
    unittest.main()
