"""Emit CI-only SQL that registers NIDAN-Bench circuits as ordinary asset rows.

The bench is synthetic; a live PostgreSQL publish has real asset foreign keys. This helper
creates the minimum master data (divisions already come from backend/db/seed.sql) so the A6
integration proof exercises the real publish path without changing any API contract. It is
never called by the engine or by the worker.
"""

from __future__ import annotations

import argparse
from datetime import date

from nidan_ai.bench.generator import generate
from nidan_ai.bench.scenarios import SCENARIO_NAMES
from nidan_ai.config import SIGNAL_KEYS


def quote(value: object) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def build_sql(scenario: str, seed: int) -> str:
    stream = generate(scenario, seed=seed)
    statements: list[str] = []
    divisions = sorted({asset.division for asset in stream.assets})
    weather_cells = sorted({asset.weather_cell for asset in stream.assets})
    relay_rooms = sorted({asset.relay_room for asset in stream.assets})
    for division in divisions:
        statements.append(
            "insert into division (id, name) values "
            f"({quote(division)}, {quote('NIDAN-Bench ' + division)}) "
            "on conflict (id) do nothing;"
        )
    for signal_key in SIGNAL_KEYS:
        statements.append(
            "insert into signal_catalog (key, label, unit, baseline, normal_band) values "
            f"({quote(signal_key)}, {quote('NIDAN-Bench ' + signal_key)}, "
            f"{quote('bench')}, 0, {quote('advisory-only')}) "
            "on conflict (key) do nothing;"
        )
    for cell in weather_cells:
        statements.append(
            "insert into weather_cell (id, label, lat, lon) values "
            f"({quote(cell)}, {quote('Bench ' + cell)}, 20.3, 85.83) "
            "on conflict (id) do nothing;"
        )
    for room in relay_rooms:
        division = room.split("/")[0]
        statements.append(
            "insert into relay_room (id, division_id) values "
            f"({quote(room)}, {quote(division)}) on conflict (id) do nothing;"
        )
    for asset in sorted(stream.assets, key=lambda item: item.asset_id):
        installed = date(2012, 4, 1).fromordinal(
            date(2012, 4, 1).toordinal() + int(asset.age_years * 30) % 2000
        )
        statements.append(
            "insert into asset (id, division_id, name, route, circuit_type, length_m, "
            "installed_on, codal_life_years, relay_model, supply_id, cable_id, relay_room_id, "
            "weather_cell_id) values ("
            + ", ".join(
                [
                    quote(asset.asset_id),
                    quote(asset.division),
                    quote(asset.asset_id + " (NIDAN-Bench)"),
                    quote(asset.route),
                    "'DC'::circuit_type",
                    str(max(1, round(asset.length_km * 1000))),
                    quote(installed.isoformat()) + "::date",
                    str(asset.codal_life_years),
                    quote("BENCH/RELAY"),
                    quote(asset.supply_id),
                    quote(asset.cable_id),
                    quote(asset.relay_room),
                    quote(asset.weather_cell),
                ]
            )
            + ") on conflict (id) do update set name = excluded.name, route = excluded.route;"
        )
    return "\n".join(statements) + "\n"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", default="monsoon-60d", choices=SCENARIO_NAMES)
    parser.add_argument("--seed", type=int, default=42)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    print(build_sql(args.scenario, args.seed), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
