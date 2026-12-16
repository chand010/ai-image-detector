import importlib.util
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "evaluate_smaug.py"
SPEC = importlib.util.spec_from_file_location("evaluate_smaug", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
evaluate = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(evaluate)


class SmaugEvaluationTests(unittest.TestCase):
    def test_confusion_matrix_and_rates(self):
        rows = [
            {"y_true": 0, "ai_score": 0.1},
            {"y_true": 0, "ai_score": 0.8},
            {"y_true": 1, "ai_score": 0.9},
            {"y_true": 1, "ai_score": 0.2},
        ]
        result = evaluate.calculate_metrics(rows, 0.5)
        self.assertEqual(result["confusion_matrix"]["rows_actual_columns_predicted"], [[1, 1], [1, 1]])
        self.assertEqual(result["false_positive_rate"], 0.5)
        self.assertEqual(result["false_negative_rate"], 0.5)
        self.assertEqual(result["accuracy"], 0.5)

    def test_threshold_is_explicit(self):
        rows = [
            {"y_true": 0, "ai_score": 0.45},
            {"y_true": 1, "ai_score": 0.55},
        ]
        result = evaluate.calculate_metrics(rows, 0.6)
        self.assertEqual(result["true_positive"], 0)
        self.assertEqual(result["true_negative"], 1)

    def test_cross_split_exact_duplicate_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            a = root / "a.bin"
            b = root / "b.bin"
            a.write_bytes(b"same image bytes")
            b.write_bytes(b"same image bytes")
            rows = [
                {"path": a, "split": "train", "line": 2},
                {"path": b, "split": "test", "line": 3},
            ]
            with self.assertRaisesRegex(ValueError, "Exact duplicate appears more than once"):
                evaluate.validate_no_cross_split_duplicates(rows)

    def test_score_rejects_nan(self):
        class Detector:
            def __call__(self, _path):
                return float("nan")
        with self.assertRaisesRegex(ValueError, "out_of_range"):
            evaluate.raw_ai_score(Detector(), Path("unused"))

    def test_manifest_rejects_path_escape(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            outside = root.parent / (root.name + "-outside-image.bin")
            outside.write_bytes(b"image")
            manifest = root / "manifest.csv"
            manifest.write_text(
                "path,label,split,source,generator\n"
                f"../{root.name}-outside-image.bin,real,test,camera,none\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "escapes"):
                evaluate.read_manifest(manifest)
            outside.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
