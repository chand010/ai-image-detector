# Smaug evaluation protocol

This evaluation is deliberately separate from the upload application. It does not change user-facing detection behavior and does not claim that the model can prove authorship.

## 1. Prepare a labelled dataset

Create a directory containing images and a CSV manifest. Every row must have:

- `path`: path relative to the manifest directory
- `label`: `real` or `ai`
- `split`: `train`, `validation`, or `test`
- `source`: camera/source collection or dataset name
- `generator`: generator name for AI images; use `none` for camera photographs

Example layout:

```text
evaluation/
  manifest.csv
  images/
    real/
    ai/
```

Example manifest:

```csv
path,label,split,source,generator
images/real/camera_001.jpg,real,test,camera_collection,none
images/ai/sd_001.png,ai,test,local_sd,stable_diffusion
images/ai/flux_001.jpg,ai,test,flux_export,flux
```

Do not use these example rows as evidence; replace them with images you have permission to evaluate. Keep the test set held out until the evaluation protocol and threshold are fixed. Split by original image/source or generation prompt where possible, not by randomly exporting near-identical variants into different splits. The runner detects exact file duplicates across splits but cannot detect near-duplicates, shared prompts, or dataset contamination inside the pretrained model.

Aim for a balanced initial pilot of at least 100 real and 100 AI images. For a stronger report, expand to several hundred per class, include multiple camera sources and at least 4-5 independent image generators, and reserve generators not used during threshold selection as an out-of-distribution test. Record the source and generator honestly; do not relabel unknown provenance as ground truth.

## 2. Install evaluation dependencies

Use the same Python environment and pinned Smaug runtime as the application:

```bash
pip install -r requirements-local-detector.txt
pip install -r requirements-evaluation.txt
```

The first model run downloads model artifacts from the pinned Hugging Face revision and needs internet access. Later runs can use the local Hugging Face cache.

## 3. Run the benchmark

From the repository root:

```bash
python scripts/evaluate_smaug.py \
  --manifest evaluation/manifest.csv \
  --threshold 0.5 \
  --output-dir evaluation-results
```

The model is loaded once per evaluation run. Only `test` rows are scored. An optional `--limit 5` is for a smoke test only and must not be reported as a benchmark.

Outputs:

- `evaluation-results/metrics.json`: aggregate metrics and breakdowns by generator and source
- `evaluation-results/predictions.csv`: per-image raw AI score and predicted label

The raw model score is preserved. The threshold is a decision rule, not a calibrated probability of authorship.

## 4. Interpret the report

Report at least:

- Confusion matrix
- Accuracy, precision, recall and F1
- False-positive rate (real photographs incorrectly called AI)
- False-negative rate (AI images incorrectly called real)
- Specificity
- ROC-AUC and average precision
- Per-generator and per-source results
- Test-set class counts, threshold, model ID and exact model revision

Do not report accuracy alone. In particular, a low false-positive rate matters if the product could wrongly accuse a real photographer of using AI. ROC-AUC and average precision are undefined for a single-class test set and are emitted as null in that case.

Do not tune the threshold on the final test set. Select a threshold using a separate validation set, document the selection rule, then evaluate it once on the held-out test set. Include confidence intervals or repeated source-level splits before making broad claims.

## 5. Limitations

- The runner detects byte-identical duplicates across manifest splits; it does not detect perceptual duplicates or training-data overlap.
- It does not independently verify labels or dataset licences.
- It does not test robustness to resizing, JPEG recompression, screenshots, crops, filters, social-media transformations, or AI-edited regions unless those examples are deliberately included.
- Results apply to the tested dataset and distribution only. They are not proof of authorship and should not be used as the sole basis for moderation, fraud, employment, academic-integrity, or legal decisions.
