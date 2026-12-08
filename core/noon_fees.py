"""noon KSA FBN fee schedule (referral + outbound), effective 10 Sep 2026. All amounts ex VAT.
Source: helpcenter.noon.partners -> Fulfilled by Noon (FBN) fees in KSA.
Wadi Enaya (account 122300) contract: health_nutrition pays a flat 20% of the sale price covering referral + shipping.
Other accounts follow the standard table."""
import math

FLAT_ACCOUNT = "122300"  # only Wadi Enaya has the flat-rate contract
FLAT_RATE = {"health_nutrition": 0.20}


def flat_rate(family, account=None):
    """Flat all-inclusive rate for this family/account, or None to use the fee table."""
    if str(account or FLAT_ACCOUNT) != FLAT_ACCOUNT:
        return None
    return FLAT_RATE.get(str(family))

# family -> (rate up to threshold, threshold SAR, rate above). None threshold = single rate.
REFERRAL = {
    "health_nutrition": (0.085, 50, 0.11),       # 8.5% up to 50 SAR, 11% above
    "baby_product": (0.08, 50, 0.15),
    "hair_personal_care": (0.09, 50, 0.125),      # other (non-generic) brands
    "skin_care": (0.09, 50, 0.125),
    "personal_care": (0.09, 50, 0.125),
    "colour_cosmetics": (0.10, None, None),         # other brands
    "electronic_personal_care": (0.13, None, None),
    "fragrance": (0.15, None, None),
    "food_beverage": (0.09, None, None),
    "cleaning_hygiene": (0.08, 50, 0.10),
    "home_decor": (0.14, None, None),
    "kitchen_dining": (0.14, None, None),
    "jewelry": (0.15, None, None),
    "automotive": (0.12, None, None),
    "toys": (0.14, None, None),
    "pet_supplies": (0.15, None, None),
    "sports_outdoors": (0.14, None, None),
    "stationery": (0.15, None, None),
}
DEFAULT_REFERRAL = (0.14, None, None)  # "All other categories"
MIN_REFERRAL = 1.0

DEFAULT_TIER, DEFAULT_WEIGHT = "standard_parcel", 0.25  # used when the SKU is not in the noon stock file


def referral_rate(family, price):
    lo, thr, hi = REFERRAL.get(str(family), DEFAULT_REFERRAL)
    return hi if thr is not None and price > thr else lo


def _pick(price, low, high):
    return low if price < 25 else high


def outbound_fee(tier, weight, price):
    """Per-unit FBN outbound fee (SAR ex VAT). weight = chargeable kg."""
    w = max(float(weight or 0), 0.0)
    tier = str(tier or DEFAULT_TIER)
    if tier == "small_envelope":
        return _pick(price, 5.5, 7.5)
    if tier == "standard_envelope":
        for lim, lo, hi in [(0.1, 6, 8), (0.25, 6.2, 8.2)]:
            if w <= lim:
                return _pick(price, lo, hi)
        return _pick(price, 6.5, 8.5)
    if tier == "large_envelope":
        return _pick(price, 7, 9)
    if tier in ("oversize", "medium_oversize", "large_oversize", "extra_oversize", "bulky"):
        for lim, lo, hi in [(1, 10, 14), (2, 11, 15), (3, 12, 16), (4, 13, 17), (5, 14, 18)]:
            if w <= lim:
                return _pick(price, lo, hi)
        if w <= 10:
            return _pick(price, 14, 18) + math.ceil(w - 5)
        for lim, lo, hi in [(15, 24, 28), (20, 29, 33), (25, 34, 38), (30, 39, 43)]:
            if w <= lim:
                return _pick(price, lo, hi)
        return _pick(price, 39, 43) + math.ceil(w - 30)
    # standard_parcel (and anything unknown)
    for lim, lo, hi in [(0.25, 7.2, 9.2), (0.5, 7.5, 9.5), (1.0, 8, 10), (1.5, 8.5, 11.5),
                        (2.0, 9, 12), (3.0, 10, 13)]:
        if w <= lim:
            return _pick(price, lo, hi)
    return _pick(price, 10, 13) + math.ceil(min(w, 12) - 3)


def fees(family, price, tier, weight, account=None):
    """(referral, outbound, total, label) for one unit, SAR ex VAT."""
    fr = flat_rate(family, account)
    if fr is not None:
        total = fr * price
        return total, 0.0, total, f"{str(family)} flat {fr:.0%}"
    ref = max(referral_rate(family, price) * price, MIN_REFERRAL)
    out = outbound_fee(tier, weight, price)
    return ref, out, ref + out, "noon FBN fee table"


def price_for_margin(cost, family, tier, weight, tax_rate, margin, account=None):
    """Lowest price (incl VAT) giving `margin` (profit / sales ex VAT). Iterates over the 25 / 50 SAR thresholds."""
    if cost is None or not cost > 0:
        return float("nan")
    p = cost * 2
    for _ in range(30):
        ref, out, total, _ = fees(family, p, tier, weight, account)
        fr = flat_rate(family, account)
        if fr is not None:
            denom = 1 / (1 + tax_rate) - fr - margin / (1 + tax_rate)
            new = cost / denom if denom > 0 else float("nan")
        else:
            r = referral_rate(family, p)
            fixed = out if ref > MIN_REFERRAL else out + MIN_REFERRAL
            rr = r if ref > MIN_REFERRAL else 0.0
            denom = 1 / (1 + tax_rate) - rr - margin / (1 + tax_rate)
            new = (cost + fixed) / denom if denom > 0 else float("nan")
        if not new == new or abs(new - p) < 0.005:
            return new
        p = new
    return p
