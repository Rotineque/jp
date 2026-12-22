"""Pay stated in a posting, as a day rate in PLN and EUR, checked against the person's floors (no LLM).

Floors: persona.yaml `pay_floors` (contract PLN/day and EUR/day, employment PLN gross/month). The two contract floors may
differ, so a rate between them is "borderline". `meets` checks one plain minimum in any currency instead (desktop app).

Exchange rates are rough constants, good enough to rank offers; they are not for invoices.
Hours: 8 per day. Monthly B2B: 21 working days. Monthly/annual salaries are compared as employment.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from jp import persona

PLN_PER = {"PLN": 1.0, "EUR": 4.25, "USD": 3.95, "GBP": 5.05, "CHF": 4.55}  # approximate, Nov 2026
HOURS_PER_DAY = 8
DAYS_PER_MONTH = 21


def _floor(key: str) -> float:
    return persona.get()["pay_floors"].get(key, 0)


_CUR = {"pln": "PLN", "zł": "PLN", "zl": "PLN", "złotych": "PLN", "eur": "EUR", "€": "EUR", "euro": "EUR",
        "usd": "USD", "$": "USD", "gbp": "GBP", "£": "GBP", "chf": "CHF"}
_CUR_RE = r"(?P<cur{n}>PLN|zł|zl|EUR|€|euro|USD|\$|GBP|£|CHF)"
_NUM = r"(?<![\d.,])(?P<{name}>\d{{1,3}}(?:[ .,]\d{{3}})+(?:[.,]\d{{2}})?(?!\d)|\d+(?:[.,]\d+)?)\s*(?P<{name}k>k\b|tys\b\.?)?"
_PER = (r"(?P<per>(?:/|per|an|a|za|na)?\s*(?:"
        r"(?P<day>day|d\b|md\b|m/d|man[- ]?day|dzień|dzien|dniówk\w*|dzienna|daily)"
        r"|(?P<hour>hour|hr\b|h\b|godz\w*|hourly)"
        r"|(?P<month>month|mth|mies\w*|monthly|mc\b|m-c)"
        r"|(?P<year>year|yr\b|annum|annual|rok\b|roku\b|rocznie|p\.?a\b\.?)))")
_GAP = r"[ \t]*(?:(?:gross|net|netto|brutto|\+\s*VAT|VAT|B2B|UoP)\b[ \t]*){0,3}"

_PATTERN = re.compile(
    rf"(?:{_CUR_RE.format(n=1)}\s*)?{_NUM.format(name='lo')}"
    rf"(?:\s*(?:-|–|—|to|do)\s*(?:{_CUR_RE.format(n=2)}\s*)?{_NUM.format(name='hi')})?"
    rf"\s*(?:{_CUR_RE.format(n=3)})?{_GAP}{_PER}",
    re.I)


@dataclass
class Rate:
    text: str            # what the posting says, as matched
    currency: str
    unit: str            # day | hour | month | year
    low: float
    high: float

    @property
    def employment(self) -> bool:
        return self.unit in ("month", "year")

    def pln_day(self, v: float) -> float:
        v *= PLN_PER[self.currency]
        return {"day": v, "hour": v * HOURS_PER_DAY, "month": v / DAYS_PER_MONTH,
                "year": v / 12 / DAYS_PER_MONTH}[self.unit]

    def pln_month(self, v: float) -> float:
        v *= PLN_PER[self.currency]
        return {"day": v * DAYS_PER_MONTH, "hour": v * HOURS_PER_DAY * DAYS_PER_MONTH,
                "month": v, "year": v / 12}[self.unit]

    @property
    def verdict(self) -> str:
        """above | borderline | below the floor (the top of a range decides whether it can reach it)."""
        if self.employment:
            lo, hi = self.pln_month(self.low), self.pln_month(self.high)
            if hi < _floor("employment_pln_month"):
                return "below"
            return "above" if lo >= _floor("employment_pln_month") else "borderline"
        lo, hi = self.pln_day(self.low), self.pln_day(self.high)
        eur_floor = _floor("contract_eur_day") * PLN_PER["EUR"]
        if hi < _floor("contract_pln_day"):
            return "below"
        return "above" if lo >= eur_floor else "borderline"

    def meets(self, minimum: float, currency: str, per: str) -> bool | None:
        """Can this pay reach `minimum`? None when only a rough exchange rate says no (a flag, not a verdict)."""
        want = Rate("", currency, per, minimum, minimum)
        have, need = self.pln_month(self.high), want.pln_month(minimum)
        if have >= need:
            return True
        return False if currency == self.currency or have < need * 0.8 else None

    def summary(self) -> str:
        def rng(f, nd=0):
            a, b = f(self.low), f(self.high)
            return f"{a:,.{nd}f}" if round(a) == round(b) else f"{a:,.{nd}f}–{b:,.{nd}f}"
        if self.employment:
            return f"{rng(self.pln_month)} PLN/month ({self.verdict} UoP floor)"
        eur = lambda v: self.pln_day(v) / PLN_PER["EUR"]  # noqa: E731
        return f"{rng(self.pln_day)} PLN/day ≈ EUR {rng(eur)}/day ({self.verdict} floor)"


def _num(s: str | None, k: str | None) -> float | None:
    if not s:
        return None
    s = s.strip()
    if re.fullmatch(r"\d{1,3}(?:[ .,]\d{3})+(?:[.,]\d{2})?", s):       # 20 000 / 20.000 / 20,000 / 1 450,00
        whole = re.sub(r"[.,]\d{2}$", "", s)
        v = float(re.sub(r"[ .,]", "", whole))
    else:
        v = float(s.replace(",", "."))
    return v * 1000 if k else v


# Money that is not this job's pay: per diems and allowances; for yearly and monthly figures also budgets and revenue
_EXTRA = re.compile(r"per diem|allowance|diet[ay]|stipend|reimburs|expenses|relocation|dodatek|zwrot", re.I)
_BUSINESS = re.compile(r"budget|revenue|turnover|funding|\bARR\b|sales|savings|contracts? worth|portfolio|obr[oó]t|przych[oó]d|budżet", re.I)


def find_all(text: str | None) -> list[Rate]:
    """Every plausible pay statement in the text, in order."""
    text = re.sub(r"[\u00a0\u2007\u2009\u202f]", " ", text or "")
    out = []
    for m in _PATTERN.finditer(text):
        cur = next((m.group(f"cur{n}") for n in (1, 2, 3) if m.group(f"cur{n}")), None)
        if not cur:
            continue
        lo, hi = _num(m.group("lo"), m.group("lok")), _num(m.group("hi"), m.group("hik"))
        if lo is None:
            continue
        if hi is not None and m.group("hik") and not m.group("lok") and lo < 1000:
            lo *= 1000                                   # "20-25k PLN"
        hi = hi if hi is not None and hi >= lo else lo
        unit = next(u for u in ("day", "hour", "month", "year") if m.group(u))
        before = re.split(r"[.;\n+(]|, ", text[max(0, m.start() - 45): m.start()])[-1]
        after = re.split(r"[.;,\n+)]|\bplus\b|\band\b", text[m.end(): m.end() + 25])[0]
        if _EXTRA.search(before) or _EXTRA.search(after):
            continue
        if unit in ("month", "year") and (_BUSINESS.search(before) or _BUSINESS.search(after) or lo == 401_000):
            continue
        r = Rate(m.group(0).strip(), _CUR[cur.lower()], unit, lo, hi)
        if _plausible(r):
            out.append(r)
    return out


def find(text: str | None) -> Rate | None:
    """The first plausible pay statement in the text, or None."""
    return next(iter(find_all(text)), None)


def _plausible(r: Rate) -> bool:
    """Drop matches that are not pay ("3 days a week", "24/7", "$5M per year")."""
    lo_pln = r.pln_day(r.low)
    if r.unit == "hour":
        return 15 <= r.low * PLN_PER[r.currency] <= 1_500
    if r.unit == "day":
        return 150 <= lo_pln <= 12_000
    if r.unit == "month":
        return 3_000 <= r.low * PLN_PER[r.currency] <= 150_000
    return 30_000 <= r.low * PLN_PER[r.currency] <= 2_500_000
