"""``antibody lab``: the general engine from a shell or a CI job."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from antibody.workbench import datasets, gate, hub, models
from antibody.workbench.datasets import Dataset, DatasetError
from antibody.workbench.experiment import (
    FORMAT,
    Edits,
    Experiment,
    Settings,
    Target,
    targets_from,
)
from antibody.workbench.features import Featurizer, OnnxEncoder, TorchEncoder
from antibody.workbench.investigation import Investigation, Progress

if TYPE_CHECKING:
    from antibody.workbench.language import LanguageExperiment

EXIT = {"ELIGIBLE": 0, "REJECT": 1, "HOLD": 2}
BAD_INPUT = 3
HUB = "hf:"


def load_dataset(args: argparse.Namespace) -> Dataset:
    columns = {"text": args.text, "label": args.label, "split": args.split}
    if args.data.startswith(HUB):
        name = args.data.removeprefix(HUB)
        rows = hub.dataset_rows(name, args.config)
        source = f"https://huggingface.co/datasets/{name}"
        return datasets.build(name, rows, source=source, **columns)
    path = Path(args.data)
    if not path.is_file():
        raise DatasetError("NO_SUCH_FILE", f"{path} does not exist")
    return datasets.load_file(path, **columns)


def load_encoder(name: str | None) -> Featurizer | None:
    """An ONNX file with tokenizer.json beside it, a safetensors directory, or hf:owner/name."""
    if name is None:
        return None
    path = hub.encoder_directory(name.removeprefix(HUB)) if name.startswith(HUB) else Path(name)
    if path.suffix == ".onnx":
        return OnnxEncoder(path, path.with_name("tokenizer.json"), threads=4)
    return TorchEncoder(path)


def _experiment(args: argparse.Namespace, dataset: Dataset) -> Investigation[Any]:
    last = [""]

    def progress(stage: str, _done: int, _total: int) -> None:
        if stage != last[0]:
            last[0] = stage
            print(f"{stage} ...", file=sys.stderr, flush=True)

    if args.language_model:
        return _language_experiment(args, dataset, progress)
    encoder = load_encoder(args.encoder)
    return Experiment(
        dataset, Settings("encoder" if encoder else "words", args.l2), encoder, progress
    )


def _language_experiment(
    args: argparse.Namespace, dataset: Dataset, progress: Progress
) -> LanguageExperiment:
    try:
        from antibody.workbench.language import LanguageExperiment, LanguageSettings
    except ImportError:
        raise DatasetError(
            "NO_TORCH", "language models need torch, transformers and peft"
        ) from None
    if args.encoder:
        raise DatasetError("TWO_MODELS", "choose an encoder or a language model")
    name = args.language_model
    path = hub.language_model_directory(name.removeprefix(HUB)) if name.startswith(HUB) else Path(name)  # fmt: skip
    settings = LanguageSettings(
        rank=args.rank, alpha=args.alpha, dropout=args.dropout, learning_rate=args.learning_rate,
        epochs=args.epochs, batch_size=args.batch_size, seed=args.seed,
        repair="continue" if args.update else "retrain",
    )  # fmt: skip
    return LanguageExperiment(dataset, path, args.runs, settings, args.device, progress)


def _write(args: argparse.Namespace, run: Investigation[Any]) -> None:
    if args.out:
        report = run.to_report(args.include_data)
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=1))
        print(f"report: {args.out}")


def _check(args: argparse.Namespace) -> int:
    run = _experiment(args, load_dataset(args))
    summary = run.dataset.summary()
    print(json.dumps({k: v for k, v in summary.items() if k != "labels"}, ensure_ascii=False, indent=1))  # fmt: skip
    overview = run.fit()
    print(f"test accuracy {overview['test']['accuracy']:.3f}, {overview['test']['cases']} cases")
    print("labels the rest of the data does not support:")
    for d in run.doubtful(args.shown):
        print(f"  {d['id']} {d['label']} -> {d['suggested']} ({d['label_probability']:.3f}): {d['text'][:100]}")  # fmt: skip
    _write(args, run)
    return 0


def _run(args: argparse.Namespace) -> int:
    run = _experiment(args, load_dataset(args))
    overview = run.fit()
    print(f"test accuracy {overview['test']['accuracy']:.3f}, {overview['test']['cases']} cases, "
          f"{len(overview['failures'])} failures on dev")  # fmt: skip
    if args.ask:
        targets = [Target(text, label) for text, label in args.ask]
    else:
        targets = targets_from(overview["failures"][: args.targets])
    if not targets:
        print("nothing to investigate: no failure on dev")
        return 0
    # Each check of a language model is a full training run, so it does none unless asked.
    verify = args.verify if args.verify is not None else 0 if args.language_model else 20
    found = run.investigate(targets, shown=args.shown, verify=verify)
    for t in targets:
        print(f"target: {t.text[:100]!r} should be {t.label}")
    for s in found["suspects"]:
        print(f"  {s['rank']:3} {s['id']} {s['score']:+.4f} {s['label']}: {s['text'][:100]}")
    if "verification" in found:
        checked = found["verification"]
        if "agreement" in checked:
            print("agreement with retraining:", json.dumps(checked["agreement"]))
        print(f"loss after retraining without the first {checked['group_size']}:",
              json.dumps({k: round(v, 3) for k, v in checked["removing_top"].items()}))  # fmt: skip
    _write(args, run)
    return 0


def _judge(args: argparse.Namespace) -> int:
    plan = json.loads(args.edits.read_text())
    try:
        targets = [Target(t["text"], t["label"]) for t in plan.pop("targets")]
        limits = gate.Limits(**plan.pop("limits", {}))
        unknown = plan.keys() - {"remove", "relabel", "weight", "add"}
    except (KeyError, TypeError) as error:
        raise DatasetError("BAD_EDITS", f"{args.edits}: {error}") from None
    if unknown or not targets:
        raise DatasetError("BAD_EDITS", f"unknown keys {sorted(unknown)}" if unknown else "no targets")  # fmt: skip
    return _decide(
        args, _experiment(args, load_dataset(args)), Edits.from_json(plan), targets, limits
    )


def _decide[M](
    args: argparse.Namespace, run: Investigation[M], edits: Edits, targets: list[Target],
    limits: gate.Limits,
) -> int:  # fmt: skip
    run.fit()
    candidate = run.repair("reviewed", edits)
    result = run.judge(candidate, targets, limits)
    verdict = result["verdict"]
    print(f"{verdict['outcome']} {' '.join(verdict['reasons'])}".strip())
    _print_rules(verdict)
    if args.model_out:
        if verdict["outcome"] != "ELIGIBLE":
            print("model not written: only an accepted repair is exported")
        else:
            print(f"model: {run.save(args.model_out, candidate.model)}")
    _write(args, run)
    return EXIT[verdict["outcome"]]


def _classifier(path: Path, encoder: Featurizer | None) -> models.Classifier:
    return models.Classifier(*models.read(path), encoder)


def _compare(args: argparse.Namespace) -> int:
    encoder = load_encoder(args.encoder)
    first, second = (_classifier(path, encoder) for path in (args.first, args.second))
    try:
        limits = gate.Limits(**json.loads(args.limits.read_text()) if args.limits else {})
    except TypeError as error:
        raise DatasetError("BAD_LIMITS", f"{args.limits}: {error}") from None
    found = models.compare(first, second, load_dataset(args), limits)
    verdict = found["verdict"]
    print(f"{verdict['outcome']} {' '.join(verdict['reasons'])}".strip())
    _print_rules(verdict)
    print(f"accuracy {verdict['before']['accuracy']:.3f} -> {verdict['after']['accuracy']:.3f}, "
          f"{verdict['fixed']} answers fixed, {verdict['broken']} broken")  # fmt: skip
    if args.out:
        args.out.write_text(json.dumps(found, ensure_ascii=False, indent=1))
        print(f"report: {args.out}")
    return EXIT[verdict["outcome"]]


def _print_rules(verdict: dict[str, Any]) -> None:
    for rule in verdict["rules"]:
        print(f"  {'ok  ' if rule['passed'] else 'FAIL'} {rule['code']}: {rule['value']} (limit {rule['limit']})")  # fmt: skip


def _predict(args: argparse.Namespace) -> int:
    model = _classifier(args.model, load_encoder(args.encoder))
    for text, p in zip(args.text, model.probabilities(args.text), strict=True):
        print(f"{model.labels[int(p.argmax())]}\t{p.max():.3f}\t{text}")
    return 0


def differences(found: Any, expected: Any, tolerance: float, path: str = "") -> list[str]:
    """Paths at which two results differ. Solver noise and timings are not results."""
    if isinstance(expected, dict):
        skipped = {"gradient_norm", "steps", "solver_residual", "method_seconds"}
        return [
            line for key, value in expected.items() if key not in skipped
            for line in (differences(found[key], value, tolerance, f"{path}.{key}")
                         if isinstance(found, dict) and key in found else [f"{path}.{key}: missing"])
        ]  # fmt: skip
    if isinstance(expected, list):
        if not isinstance(found, list) or len(found) != len(expected):
            return [f"{path}: different length"]
        return [
            line for i, (a, b) in enumerate(zip(found, expected, strict=True))
            for line in differences(a, b, tolerance, f"{path}[{i}]")
        ]  # fmt: skip
    if isinstance(expected, float) and isinstance(found, int | float):
        ok = abs(found - expected) <= tolerance * max(1.0, abs(expected))
        return [] if ok else [f"{path}: {found} instead of {expected}"]
    return [] if found == expected else [f"{path}: {found!r} instead of {expected!r}"]


def replay(report: dict[str, Any], encoder: Featurizer | None, tolerance: float) -> list[str]:
    """Repeat every stage of a report, from either runtime, and list what came out differently."""
    if report.get("format") != FORMAT:
        raise DatasetError("UNKNOWN_REPORT", "not an experiment report of this project")
    if "records" not in report:
        raise DatasetError("NO_DATA", "the report was written without its data; tick “Include the data”")  # fmt: skip
    described = report["dataset"]
    dataset = datasets.from_records(described["name"], report["records"])
    settings = Settings(**report["settings"])
    run = Experiment(dataset, settings, encoder)
    found = [] if dataset.fingerprint == described["fingerprint"] else ["dataset.fingerprint"]
    found += differences(run.fit(), report["overview"], tolerance, "overview")
    for i, past in enumerate(report["investigations"]):
        again = run.investigate(
            [Target(**t) for t in past["targets"]], past["methods"], len(past["suspects"]),
            len(past.get("verification", {}).get("records", ())),
        )  # fmt: skip
        found += differences(again, past, tolerance, f"investigations[{i}]")
    for i, past in enumerate(report["candidates"]):
        targets = [Target(t["text"], t["label"], t["record_id"]) for t in past["targets"]]
        again = run.judge(
            run.repair(past["name"], Edits.from_json(past["edits"])), targets,
            gate.Limits(**past["limits"]),
        )  # fmt: skip
        found += differences(again, past, tolerance, f"candidates[{i}]")
    return found


def _replay(args: argparse.Namespace) -> int:
    report = json.loads(args.report.read_text())
    changed = replay(report, load_encoder(args.encoder), args.tolerance)
    print("\n".join(changed[:40]) or "every result was reproduced")
    return int(bool(changed))


def _track(args: argparse.Namespace) -> int:
    try:
        from antibody.ml import tracking
    except ImportError:
        raise DatasetError("NO_MLFLOW", "install mlflow-skinny, alembic and sqlalchemy") from None
    report = json.loads(args.report.read_text())
    if report.get("format") != FORMAT:
        raise DatasetError("UNKNOWN_REPORT", "not an experiment report of this project")
    store = tracking.client(args.store)
    added = tracking.record_report(store, args.store, report, args.report)
    print(f"{'added to' if added else 'already in'} {args.store / 'mlflow.db'}")
    return 0


def _guarded(action: Callable[[argparse.Namespace], int]) -> Callable[[argparse.Namespace], None]:
    def run(args: argparse.Namespace) -> None:
        try:
            code = action(args)
        except (DatasetError, ValueError, OSError) as error:
            print(f"error: {getattr(error, 'code', type(error).__name__)}: {error}", file=sys.stderr)  # fmt: skip
            code = BAD_INPUT
        sys.exit(code)

    return run


def register(commands: Any) -> None:
    lab = commands.add_parser("lab", help="diagnose and repair a text classifier on your data")
    stages = lab.add_subparsers(dest="stage", required=True)

    def stage(name: str, action: Callable[[argparse.Namespace], int], text: str) -> Any:
        parser = stages.add_parser(name, help=text)
        parser.set_defaults(run=_guarded(action))
        parser.add_argument("--encoder", help="ONNX file, safetensors directory or hf:owner/name")
        return parser

    track = stages.add_parser("track", help="copy a report into a local MLflow store")
    track.set_defaults(run=_guarded(_track))
    track.add_argument("report", type=Path)
    track.add_argument("--store", type=Path, default=Path(".antibody"))

    def table(parser: Any) -> Any:
        parser.add_argument("data", help="CSV, TSV, JSON, JSONL or Parquet file, or hf:owner/name")
        for column in ("text", "label", "split"):
            parser.add_argument(f"--{column}", help=f"{column} column; guessed from its name")
        parser.add_argument("--config", help="configuration of a Hugging Face dataset")
        parser.add_argument("--out", type=Path, help="write the report here")
        return parser

    def data(parser: Any) -> Any:
        table(parser)
        parser.add_argument("--l2", type=float, default=0.1)
        model = parser.add_argument_group("language model with LoRA")
        model.add_argument("--language-model", help="safetensors directory or hf:owner/name")
        model.add_argument("--device", default="auto", help="auto, cpu or cuda")
        model.add_argument("--rank", type=int, default=8)
        model.add_argument("--alpha", type=int, help="twice the rank if not given")
        model.add_argument("--dropout", type=float, default=0.0)
        model.add_argument("--learning-rate", type=float, default=1e-3)
        model.add_argument("--epochs", type=int, default=3)
        model.add_argument("--batch-size", type=int, default=8)
        model.add_argument("--seed", type=int, default=0)
        model.add_argument(
            "--runs", type=Path, default=Path(".antibody/lab/runs"), help="checkpoints"
        )
        model.add_argument(
            "--update",
            action="store_true",
            help="repair by teaching the trained adapter the changes instead of retraining",
        )
        parser.add_argument(
            "--include-data", action="store_true", help="so that it can be replayed"
        )
        return parser

    check = data(stage("check", _check, "data problems and doubtful labels"))
    check.add_argument("--shown", type=int, default=20)
    run = data(stage("run", _run, "train, find failures, rank training records, verify"))
    run.add_argument("--targets", type=int, default=1, help="investigate the first N failures")
    run.add_argument("--ask", nargs=2, action="append", metavar=("TEXT", "LABEL"))
    run.add_argument("--shown", type=int, default=20)
    run.add_argument("--verify", type=int, help="records checked by retraining")
    judge = data(stage("judge", _judge, "apply reviewed edits, retrain, decide by exit code"))
    judge.add_argument("--edits", type=Path, required=True)
    judge.add_argument("--model-out", type=Path, help="directory for an accepted model")
    compare = stage("compare", _compare, "decide whether one saved model may replace another")
    compare.add_argument("first", type=Path, help="directory or JSON file of the model in use")
    compare.add_argument("second", type=Path)
    table(compare)
    compare.add_argument("--limits", type=Path, help="JSON file with limits that differ")
    predict = stage("predict", _predict, "answer texts with a saved model")
    predict.add_argument("model", type=Path)
    predict.add_argument("text", nargs="+")
    again = stage("replay", _replay, "repeat a report from the browser or from here")
    again.add_argument("report", type=Path)
    again.add_argument("--tolerance", type=float, default=1e-5)
