#!/usr/bin/env python3
"""Evaluate the pinned Smaug model against a labelled, held-out image manifest.

Manifest CSV columns:
  path,label,split,source,generator
Labels are 'real' or 'ai'; splits are 'train', 'validation', or 'test'.
Image files must live beneath the manifest directory. The script hashes all
manifest files to detect exact duplicates crossing split boundaries, then
runs inference only on rows whose split is 'test'.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import importlib.util
import json
import math
import sys
import os
from collections import defaultdict
from pathlib import Path
from typing import Any

DEFAULT_MODEL_REVISION = "c7c95951e04a87b884a4ad479401b1128c3903bd"
VALID_LABELS = {"real": 0, "ai": 1}
VALID_SPLITS = {"train", "validation", "test"}
REQUIRED_COLUMNS = {"path", "label", "split", "source", "generator"}


def load_smaug_helper() -> Any:
    helper_path = Path(__file__).resolve().with_name("smaug_detect.py")
    spec = importlib.util.spec_from_file_location("smaug_detect", helper_path)
    if spec is None or spec.loader is None:
        raise RuntimeError("Could not load the Smaug inference helper")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_manifest(manifest_path: Path) -> list[dict[str, Any]]:
    root = manifest_path.resolve().parent
    with manifest_path.open("r", encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        columns = set(reader.fieldnames or [])
        missing = REQUIRED_COLUMNS - columns
        if missing:
            raise ValueError("Manifest missing required columns: " + ", ".join(sorted(missing)))
        rows: list[dict[str, Any]] = []
        for line_number, raw in enumerate(reader, start=2):
            label = (raw.get("label") or "").strip().lower()
            split = (raw.get("split") or "").strip().lower()
            rel_path = (raw.get("path") or "").strip()
            source = (raw.get("source") or "").strip()
            generator = (raw.get("generator") or "").strip()
            if label not in VALID_LABELS:
                raise ValueError(f"Line {line_number}: label must be real or ai")
            if split not in VALID_SPLITS:
                raise ValueError(f"Line {line_number}: split must be train, validation, or test")
            if not rel_path or not source or not generator:
                raise ValueError(f"Line {line_number}: path, source and generator are required")
            image_path = (root / rel_path).resolve()
            if not image_path.is_relative_to(root):
                raise ValueError(f"Line {line_number}: image path escapes the manifest directory")
            if not image_path.is_file():
                raise ValueError(f"Line {line_number}: image file does not exist: {rel_path}")
            rows.append({
                "path": image_path,
                "relative_path": rel_path,
                "label": label,
                "y_true": VALID_LABELS[label],
                "split": split,
                "source": source,
                "generator": generator,
                "line": line_number,
            })
    if not rows:
        raise ValueError("Manifest contains no image rows")
    return rows


def validate_no_cross_split_duplicates(rows: list[dict[str, Any]]) -> None:
    seen: dict[str, tuple[str, int]] = {}
    for row in rows:
        digest = sha256_file(row["path"])
        previous = seen.get(digest)
        if previous:
            raise ValueError(
                f"Exact duplicate appears more than once: manifest lines "
                f"{previous[1]} ({previous[0]}) and {row['line']} ({row['split']})"
            )
        seen[digest] = (row["split"], row["line"])


def raw_ai_score(detector: Any, image_path: Path) -> float:
    raw = detector(str(image_path))
    if isinstance(raw, (list, tuple)):
        if len(raw) != 1:
            raise ValueError("model_return_shape_unrecognized")
        raw = raw[0]
    try:
        score = float(raw)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("model_score_unrecognized") from exc
    if not math.isfinite(score) or score < 0.0 or score > 1.0:
        raise ValueError("model_score_out_of_range")
    return score


def confusion_counts(y_true: list[int], y_pred: list[int]) -> dict[str, int]:
    tp = sum(a == 1 and b == 1 for a, b in zip(y_true, y_pred))
    tn = sum(a == 0 and b == 0 for a, b in zip(y_true, y_pred))
    fp = sum(a == 0 and b == 1 for a, b in zip(y_true, y_pred))
    fn = sum(a == 1 and b == 0 for a, b in zip(y_true, y_pred))
    return {"true_positive": tp, "true_negative": tn, "false_positive": fp, "false_negative": fn}


def safe_div(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def calculate_metrics(records: list[dict[str, Any]], threshold: float) -> dict[str, Any]:
    if not records:
        raise ValueError("No predictions to evaluate")
    y_true = [int(row["y_true"]) for row in records]
    scores = [float(row["ai_score"]) for row in records]
    y_pred = [int(score >= threshold) for score in scores]
    counts = confusion_counts(y_true, y_pred)
    tp, tn, fp, fn = (counts[k] for k in ("true_positive", "true_negative", "false_positive", "false_negative"))
    precision = safe_div(tp, tp + fp)
    recall = safe_div(tp, tp + fn)
    specificity = safe_div(tn, tn + fp)
    accuracy = safe_div(tp + tn, len(records))
    f1 = safe_div(2 * precision * recall, precision + recall) if precision is not None and recall is not None else None

    try:
        from sklearn.metrics import average_precision_score, roc_auc_score
        auc = float(roc_auc_score(y_true, scores)) if len(set(y_true)) == 2 else None
        average_precision = float(average_precision_score(y_true, scores)) if len(set(y_true)) == 2 else None
    except ImportError as exc:
        raise RuntimeError("Install requirements-evaluation.txt to calculate ROC-AUC and PR-AUC") from exc

    return {
        "sample_count": len(records),
        "threshold": threshold,
        "accuracy": accuracy,
        "precision": precision,
        "recall": recall,
        "specificity": specificity,
        "f1": f1,
        "false_positive_rate": safe_div(fp, fp + tn),
        "false_negative_rate": safe_div(fn, fn + tp),
        "roc_auc": auc,
        "average_precision": average_precision,
        "confusion_matrix": {
            "labels": ["real", "ai"],
            "rows_actual_columns_predicted": [[tn, fp], [fn, tp]],
        },
        **counts,
    }


def grouped_metrics(records: list[dict[str, Any]], threshold: float, field: str) -> dict[str, Any]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in records:
        groups[str(row[field])].append(row)
    output: dict[str, Any] = {}
    for name, group in sorted(groups.items()):
        # AUC is undefined for a group containing only one class; calculate_metrics
        # intentionally returns null in that case rather than fabricating a value.
        output[name] = calculate_metrics(group, threshold)
    return output


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True, help="CSV manifest")
    parser.add_argument("--threshold", type=float, default=0.5, help="AI-score decision threshold (default: 0.5)")
    parser.add_argument("--output-dir", type=Path, default=Path("evaluation-results"))
    parser.add_argument("--limit", type=int, default=0, help="Optional smoke-test cap; never use for reported benchmarks")
    args = parser.parse_args()

    if not 0.0 < args.threshold < 1.0:
        parser.error("--threshold must be strictly between 0 and 1")
    try:
        rows = read_manifest(args.manifest)
        validate_no_cross_split_duplicates(rows)
        test_rows = [row for row in rows if row["split"] == "test"]
        if not test_rows:
            raise ValueError("Manifest has no test rows")
        if args.limit:
            if args.limit < 1:
                parser.error("--limit must be positive")
            test_rows = test_rows[:args.limit]
        if len({row["y_true"] for row in test_rows}) < 2:
            print("WARNING: test set contains only one class; ROC-AUC and PR-AUC will be null.", file=sys.stderr)

        helper = load_smaug_helper()
        detector = helper.load_detector()  # Load the model once for the whole evaluation.
        predictions: list[dict[str, Any]] = []
        for index, row in enumerate(test_rows, start=1):
            score = raw_ai_score(detector, row["path"])
            predictions.append({
                "path": row["relative_path"],
                "label": row["label"],
                "split": row["split"],
                "source": row["source"],
                "generator": row["generator"],
                "ai_score": score,
                "predicted_label": "ai" if score >= args.threshold else "real",
            })
            print(f"[{index}/{len(test_rows)}] {row['relative_path']} -> {score:.4f}", file=sys.stderr)

        metrics = {
            "model_id": helper.MODEL_ID,
            "model_revision": (os.environ.get("SMAUG_MODEL_REVISION", DEFAULT_MODEL_REVISION).strip() or DEFAULT_MODEL_REVISION),
            "manifest": str(args.manifest),
            "evaluation_split": "test",
            "threshold": args.threshold,
            "metrics": calculate_metrics(predictions, args.threshold),
            "by_generator": grouped_metrics(predictions, args.threshold, "generator"),
            "by_source": grouped_metrics(predictions, args.threshold, "source"),
            "warning": "Experimental benchmark. Results apply only to this dataset and distribution; not proof of image authorship.",
        }
        args.output_dir.mkdir(parents=True, exist_ok=True)
        (args.output_dir / "metrics.json").write_text(json.dumps(metrics, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        with (args.output_dir / "predictions.csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(predictions[0].keys()))
            writer.writeheader()
            writer.writerows(predictions)
        print(json.dumps(metrics, indent=2, allow_nan=False))
        print(f"Saved metrics and predictions to {args.output_dir}", file=sys.stderr)
        return 0
    except Exception as exc:
        print(f"Evaluation failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
