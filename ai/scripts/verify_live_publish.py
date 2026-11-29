"""Live-HTTP A6 acceptance check: publish, idempotent replay, and API read-back.

This script deliberately uses the real worker CLI entry point and a real FastAPI server
over HTTP. It never calls a command endpoint: the only writes are the two allowed ingest
routes used by ``nidan_ai.worker.publish``. Optional PostgreSQL counts prove that a replay
does not create duplicate ``risk_assessment`` rows.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import time
from pathlib import Path
from typing import Any

import httpx


def _worker_once(args: list[str]) -> tuple[int, dict[str, Any], str]:
    """Invoke the worker CLI in-process and parse its JSON summary."""
    from nidan_ai.worker.run import main

    stdout = io.StringIO()
    stderr = io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        return_code = main(args)
    text = stdout.getvalue().strip()
    if not text:
        raise RuntimeError(
            f"Worker produced no JSON summary (rc={return_code}): {stderr.getvalue()}"
        )
    return return_code, json.loads(text), stderr.getvalue()


def _wait_for_api(client: httpx.Client, attempts: int = 30) -> None:
    last_error: Exception | None = None
    for _ in range(attempts):
        try:
            response = client.get("/healthz")
            if response.status_code == 200:
                return
            last_error = RuntimeError(f"/healthz returned {response.status_code}")
        except Exception as exc:  # pragma: no cover - retry path
            last_error = exc
        time.sleep(1.0)
    raise RuntimeError(f"Backend did not become healthy: {last_error}")


def _risk_rows(dsn: str | None, snapshot_id: str) -> int | None:
    if not dsn:
        return None
    import psycopg

    with psycopg.connect(dsn) as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "select count(*) from risk_assessment where snapshot_id = %s", (snapshot_id,)
            )
            return int(cursor.fetchone()[0])


def _check(condition: bool, message: str, errors: list[str]) -> None:
    if not condition:
        errors.append(message)


def run(args: argparse.Namespace) -> dict[str, Any]:
    os.environ["NIDAN_AI_API_BASE_URL"] = args.base_url
    os.environ.setdefault("NIDAN_AI_AUTH_MODE", "dev")
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    errors: list[str] = []
    with httpx.Client(base_url=args.base_url, timeout=args.timeout) as reader:
        _wait_for_api(reader)

        cli = [
            "--scenario",
            args.scenario,
            "--seed",
            str(args.seed),
            "--publish",
            "--out",
            str(out_dir / "payload_first.json"),
        ]
        first_rc, first, first_stderr = _worker_once(cli)
        _check(first_rc == 0, f"first publish rc={first_rc}: {first_stderr}", errors)
        _check(bool(first.get("modelRunId")), "first publish missing modelRunId", errors)
        _check(bool(first.get("snapshotId")), "first publish missing snapshotId", errors)
        _check(
            int(first.get("assessmentsWritten", 0)) >= 1,
            "first publish wrote no assessments",
            errors,
        )
        _check(
            bool(first.get("idempotentReplay")) is False,
            "first publish was incorrectly an idempotent replay",
            errors,
        )
        (out_dir / "publish_first.json").write_text(
            json.dumps(first, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )

        alerts_resp = reader.get("/v1/alerts")
        _check(alerts_resp.status_code == 200, "GET /v1/alerts failed", errors)
        alerts_first = alerts_resp.json() if alerts_resp.status_code == 200 else []
        health_resp = reader.get("/v1/models/health")
        _check(health_resp.status_code == 200, "GET /v1/models/health failed", errors)
        health = health_resp.json() if health_resp.status_code == 200 else {}

        payload_path = out_dir / "payload_first.json"
        payload = (
            json.loads(payload_path.read_text(encoding="utf-8")) if payload_path.exists() else {}
        )
        published_signature = payload.get("modelHealth", {}).get("signature")
        _check(
            bool(published_signature),
            "published payload has no model-health signature",
            errors,
        )
        if args.strict_health_signature:
            _check(
                bool(health) and health.get("signature") == published_signature,
                "model health signature does not match published payload",
                errors,
            )

        published = payload.get("assessments", [])
        by_asset = {
            str(item.get("assetId")): item for item in alerts_first if isinstance(item, dict)
        }
        rendered: list[dict[str, Any]] = []
        deferred_preserved: list[str] = []
        for assessment in published:
            asset_id = str(assessment.get("assetId"))
            alert = by_asset.get(asset_id)
            if alert is None:
                errors.append(f"published asset {asset_id} missing from /v1/alerts")
                continue
            # A deferred alert is a human workflow hold: publish_model_run deliberately
            # leaves it on its current assessment. Verify the assessment was written,
            # but do not expect the deferred alert's explanation/ranking to change.
            if alert.get("deferral"):
                deferred_preserved.append(asset_id)
                continue
            sent_explanation = assessment.get("explanation", {})
            sent_ranking = assessment.get("ranking", {})
            _check(
                alert.get("explanation", {}).get("physics", {}).get("headline")
                == sent_explanation.get("physics", {}).get("headline"),
                f"explanation headline not read back for {asset_id}",
                errors,
            )
            _check(
                abs(
                    float(alert.get("ranking", {}).get("calibratedRisk", -1))
                    - float(sent_ranking.get("calibratedRisk", 0))
                )
                < 1e-9,
                f"ranking calibratedRisk not read back for {asset_id}",
                errors,
            )
            _check(
                "h7d" in alert.get("risk", {}) and "h7D" not in alert.get("risk", {}),
                f"risk.h7d alias not serialized for {asset_id}",
                errors,
            )
            rendered.append(
                {
                    "assetId": asset_id,
                    "h7d": alert.get("risk", {}).get("h7d"),
                    "h7dAliasCorrect": (
                        "h7d" in alert.get("risk", {}) and "h7D" not in alert.get("risk", {})
                    ),
                    "headline": alert.get("explanation", {}).get("physics", {}).get("headline"),
                }
            )

        rows_before = _risk_rows(args.database_url, str(first.get("snapshotId", "")))

        replay_cli = list(cli)
        replay_cli[-1] = str(out_dir / "payload_replay.json")
        replay_rc, replay, replay_stderr = _worker_once(replay_cli)
        _check(replay_rc == 0, f"replay rc={replay_rc}: {replay_stderr}", errors)
        _check(replay.get("idempotentReplay") is True, "replay was not idempotent", errors)
        _check(
            int(replay.get("assessmentsWritten", -1)) == 0,
            "idempotent replay wrote duplicate assessments",
            errors,
        )
        _check(
            replay.get("modelRunId") == first.get("modelRunId"),
            "replay created a different model_run",
            errors,
        )
        _check(
            replay.get("snapshotId") == first.get("snapshotId"),
            "replay used a different snapshot",
            errors,
        )
        (out_dir / "publish_replay.json").write_text(
            json.dumps(replay, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )

        rows_after = _risk_rows(args.database_url, str(first.get("snapshotId", "")))
        if rows_before is not None and rows_after is not None:
            _check(rows_before == rows_after, "replay duplicated risk_assessment rows", errors)

        alerts_after = reader.get("/v1/alerts").json()
        asset_ids_before = sorted(
            str(item.get("assetId")) for item in alerts_first if isinstance(item, dict)
        )
        asset_ids_after = sorted(
            str(item.get("assetId")) for item in alerts_after if isinstance(item, dict)
        )
        _check(asset_ids_before == asset_ids_after, "replay changed the alert inventory", errors)
        health_after = reader.get("/v1/models/health")
        _check(
            health_after.status_code == 200
            and health_after.json().get("signature") == health.get("signature"),
            "model health changed after replay",
            errors,
        )

    evidence = {
        "baseUrl": args.base_url,
        "scenario": args.scenario,
        "seed": args.seed,
        "firstPublish": {
            "modelRunId": first.get("modelRunId"),
            "snapshotId": first.get("snapshotId"),
            "assessmentsWritten": first.get("assessmentsWritten"),
            "alertsUpdated": first.get("alertsUpdated"),
            "telemetryAccepted": first.get("telemetryAccepted"),
            "idempotentReplay": first.get("idempotentReplay"),
        },
        "replay": {
            "modelRunId": replay.get("modelRunId"),
            "snapshotId": replay.get("snapshotId"),
            "assessmentsWritten": replay.get("assessmentsWritten"),
            "idempotentReplay": replay.get("idempotentReplay"),
        },
        "readBack": {
            "alertCount": len(alerts_first),
            "renderedSamples": rendered[:3],
            "deferredAlertsPreserved": deferred_preserved,
            "modelHealthSignature": health.get("signature"),
            "riskAssessmentRowsBefore": rows_before,
            "riskAssessmentRowsAfter": rows_after,
        },
        "errors": errors,
        "ok": not errors,
    }
    (out_dir / "live_publish_evidence.json").write_text(
        json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return evidence


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--scenario", default="monsoon-60d")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--out-dir", default="artifacts/live-publish")
    parser.add_argument("--database-url", default=os.environ.get("DATABASE_URL"))
    parser.add_argument("--strict-health-signature", action="store_true")
    parser.add_argument("--timeout", type=float, default=30.0)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    evidence = run(parse_args(argv))
    print(json.dumps(evidence, indent=2, sort_keys=True))
    return 0 if evidence["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
