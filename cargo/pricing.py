"""Freight rate calculation.

Chargeable weight is the greater of actual and volumetric weight, using the industry divisors:

| mode | volumetric weight |
|---|---|
| air  | L x W x H (cm) / 6000  (IATA) |
| road / rail | L x W x H (cm) / 5000 |
| sea  | 1 m3 = 1000 kg ("weight or measure", W/M) |

Price = (base + per-kg x chargeable weight x distance factor) x service multiplier
        + fuel surcharge + insurance, then GST.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from .models import Mode, Service

D = Decimal
CENT = D("0.01")

VOLUMETRIC_DIVISOR = {Mode.AIR: D(6000), Mode.ROAD: D(5000), Mode.RAIL: D(5000)}
SEA_KG_PER_M3 = D(1000)


@dataclass(frozen=True)
class RateCard:
    base: Decimal          # per shipment
    per_kg: Decimal        # per chargeable kg for the first 500 km
    per_extra_km_pct: Decimal  # % uplift of the per-kg charge per extra 100 km beyond 500 km
    minimum: Decimal       # minimum freight charge


RATE_CARDS: dict[Mode, RateCard] = {
    Mode.ROAD: RateCard(D("150"), D("6.50"), D("8"), D("400")),
    Mode.RAIL: RateCard(D("200"), D("4.00"), D("5"), D("600")),
    Mode.AIR: RateCard(D("500"), D("38.00"), D("3"), D("1500")),
    Mode.SEA: RateCard(D("2500"), D("2.20"), D("1"), D("5000")),
}
EXPRESS_MULTIPLIER = D("1.5")
FUEL_SURCHARGE_PCT = D("12")
INSURANCE_PCT = D("0.5")        # of declared value
INSURANCE_MINIMUM = D("50")
GST_PCT = D("18")


def money(x: Decimal) -> Decimal:
    return x.quantize(CENT, rounding=ROUND_HALF_UP)


def volume_m3(length_cm: Decimal, width_cm: Decimal, height_cm: Decimal) -> Decimal:
    return D(length_cm) * D(width_cm) * D(height_cm) / D(1_000_000)


def volumetric_kg(mode: Mode, length_cm, width_cm, height_cm, pieces: int = 1) -> Decimal:
    if mode == Mode.SEA:
        vol = volume_m3(length_cm, width_cm, height_cm) * pieces * SEA_KG_PER_M3
    else:
        vol = D(length_cm) * D(width_cm) * D(height_cm) * pieces / VOLUMETRIC_DIVISOR[mode]
    return money(vol)


def chargeable_kg(mode: Mode, weight_kg, length_cm, width_cm, height_cm, pieces: int = 1) -> Decimal:
    """Greater of actual weight (all pieces) and volumetric weight, rounded up to the next 0.5 kg."""
    actual = D(weight_kg)
    w = max(actual, volumetric_kg(mode, length_cm, width_cm, height_cm, pieces))
    halves = (w * 2).to_integral_value(rounding="ROUND_CEILING")
    return (halves / 2).quantize(D("0.1"))


def distance_factor(mode: Mode, distance_km: int) -> Decimal:
    extra = max(0, distance_km - 500)
    steps = D(-(-extra // 100))  # ceil(extra / 100)
    return 1 + steps * RATE_CARDS[mode].per_extra_km_pct / 100


@dataclass(frozen=True)
class Quote:
    mode: Mode
    service: Service
    distance_km: int
    actual_kg: Decimal
    volumetric_kg: Decimal
    chargeable_kg: Decimal
    lines: list[dict]
    subtotal: Decimal
    tax: Decimal
    total: Decimal

    def as_dict(self) -> dict:
        return {
            "mode": self.mode.value, "service": self.service.value, "distance_km": self.distance_km,
            "actual_kg": str(self.actual_kg), "volumetric_kg": str(self.volumetric_kg),
            "chargeable_kg": str(self.chargeable_kg), "lines": self.lines,
            "subtotal": str(self.subtotal), "tax": str(self.tax), "total": str(self.total),
        }


def quote(mode: Mode, service: Service, distance_km: int, weight_kg, length_cm, width_cm, height_cm,
          pieces: int = 1, declared_value=D(0)) -> Quote:
    if D(weight_kg) <= 0 or min(D(length_cm), D(width_cm), D(height_cm)) <= 0 or pieces <= 0:
        raise ValueError("weight, dimensions and pieces must be positive")
    if distance_km <= 0:
        raise ValueError("distance must be positive")
    card = RATE_CARDS[mode]
    vol = volumetric_kg(mode, length_cm, width_cm, height_cm, pieces)
    charge_kg = chargeable_kg(mode, weight_kg, length_cm, width_cm, height_cm, pieces)

    freight = card.base + card.per_kg * charge_kg * distance_factor(mode, distance_km)
    freight = max(freight, card.minimum)
    if service == Service.EXPRESS:
        freight *= EXPRESS_MULTIPLIER
    freight = money(freight)
    fuel = money(freight * FUEL_SURCHARGE_PCT / 100)
    insurance = D(0)
    if D(declared_value) > 0:
        insurance = money(max(D(declared_value) * INSURANCE_PCT / 100, INSURANCE_MINIMUM))

    lines = [
        {"item": f"Freight ({mode.value}, {service.value}, {charge_kg} kg x {distance_km} km)", "amount": str(freight)},
        {"item": f"Fuel surcharge {FUEL_SURCHARGE_PCT}%", "amount": str(fuel)},
    ]
    if insurance:
        lines.append({"item": f"Insurance {INSURANCE_PCT}% of declared value", "amount": str(insurance)})
    subtotal = money(freight + fuel + insurance)
    tax = money(subtotal * GST_PCT / 100)
    lines.append({"item": f"GST {GST_PCT}%", "amount": str(tax)})
    return Quote(mode, service, distance_km, D(weight_kg), vol, charge_kg, lines, subtotal, tax, money(subtotal + tax))
