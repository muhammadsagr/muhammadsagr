"""محرك القرار: يحوّل بيانات المخزون والمبيعات إلى قرارات شراء وتصريف.

لا يعتمد على Streamlit، فيمكن اختباره أو ربطه بواجهة أخرى.
ترقيم الأيام: اليوم 0 هو أول يوم بعد تاريخ الجرد.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, timedelta

import numpy as np
import pandas as pd
from hijridate import Gregorian, Hijri

EPS = 1e-6
SEASON_LEAD_DAYS = 14  # المتاجر تخزّن لرمضان قبل بدايته بنحو أسبوعين
REVIEW_DAYS = 7        # يُفترض أن الشراء يُراجع أسبوعيًا
SAFETY_Z = {"90%": 1.28, "95%": 1.65, "98%": 2.05}

URGENT, ORDER, OK = "عاجل", "اطلب الآن", "كافٍ"


@dataclass
class Settings:
    baseline_days: int = 56      # عدد أيام المبيعات التي يُحسب منها المتوسط
    coverage_days: int = 30      # كم يومًا يغطي أمر الشراء الواحد
    service_level: str = "95%"
    expiry_horizon: int = 180    # لا نحكم على صلاحية أبعد من ذلك
    use_ramadan: bool = True


@dataclass
class Batch:
    qty: float
    sell_until: float            # عدد الأيام التي يمكن بيع الدفعة خلالها (inf = بلا صلاحية)
    available_from: int = 0
    label: str = ""
    expiry: pd.Timestamp | None = None
    on_hand: bool = True


@dataclass
class Simulation:
    unmet: np.ndarray            # طلب لم يُلبَّ في كل يوم
    stock: np.ndarray            # المخزون القابل للبيع نهاية كل يوم
    waste: dict[int, float] = field(default_factory=dict)  # رقم الدفعة -> الكمية التالفة
    sold: dict[int, float] = field(default_factory=dict)

    @property
    def cover_days(self) -> int | None:
        """عدد الأيام الكاملة قبل أول نقص، أو None إن لم يحدث نقص."""
        short = np.flatnonzero(self.unmet > EPS)
        return int(short[0]) if len(short) else None


def simulate(batches: list[Batch], demand: np.ndarray) -> Simulation:
    """محاكاة يومية: يُصرف الأقرب انتهاءً أولًا (FEFO)."""
    left = [b.qty for b in batches]
    order = sorted(range(len(batches)), key=lambda i: (batches[i].sell_until, batches[i].available_from))
    sim = Simulation(np.zeros(len(demand)), np.zeros(len(demand)), sold={i: 0.0 for i in order})

    for day, need in enumerate(demand):
        usable = 0.0
        for i in order:
            b = batches[i]
            if day >= b.sell_until:
                if left[i] > EPS:
                    sim.waste[i] = left[i]
                    left[i] = 0.0
                continue
            if day < b.available_from:
                continue
            take = min(left[i], need)
            left[i] -= take
            need -= take
            sim.sold[i] += take
            usable += left[i]
        sim.unmet[day] = max(need, 0.0)
        sim.stock[day] = usable
    # دفعة تنتهي مع نهاية المحاكاة بالضبط
    for i in order:
        if batches[i].sell_until <= len(demand) and left[i] > EPS:
            sim.waste[i] = left[i]
    return sim


# ---------------------------------------------------------------- رمضان
def ramadan_season(hijri_year: int) -> tuple[date, date]:
    """(بداية التخزين لرمضان، آخر يوم في رمضان) حسب تقويم أم القرى."""
    start = Hijri(hijri_year, 9, 1).to_gregorian()
    end = Hijri(hijri_year, 10, 1).to_gregorian() - timedelta(days=1)
    return start - timedelta(days=SEASON_LEAD_DAYS), end


def seasons_between(first: date, last: date) -> list[tuple[date, date]]:
    y0 = Gregorian(first.year, first.month, first.day).to_hijri().year
    y1 = Gregorian(last.year, last.month, last.day).to_hijri().year
    return [s for s in map(ramadan_season, range(y0, y1 + 1)) if s[1] >= first and s[0] <= last]


def season_mask(days: pd.DatetimeIndex) -> np.ndarray:
    mask = np.zeros(len(days), dtype=bool)
    if len(days):
        for start, end in seasons_between(days[0].date(), days[-1].date()):
            mask |= (days >= pd.Timestamp(start)) & (days <= pd.Timestamp(end))
    return mask


# ---------------------------------------------------------------- الطلب
def daily_sales(sales: pd.DataFrame, codes: list[str], as_of: pd.Timestamp) -> pd.DataFrame:
    """جدول يومي (الأيام × الأصناف)، والأيام بلا مبيعات = صفر."""
    s = sales[sales["date"] <= as_of]
    if s.empty:
        return pd.DataFrame(0.0, index=pd.DatetimeIndex([as_of]), columns=codes)
    table = s.pivot_table(index="date", columns="code", values="qty", aggfunc="sum")
    days = pd.date_range(s["date"].min(), as_of, freq="D")
    return table.reindex(index=days, columns=codes).fillna(0.0)


def baseline(series: pd.Series, in_season: np.ndarray, days: int) -> tuple[float, float]:
    """(متوسط، انحراف) المبيعات اليومية لآخر أيام خارج موسم رمضان."""
    sold = np.flatnonzero(series.to_numpy() > 0)
    if not len(sold):
        return 0.0, 0.0
    # الصنف الجديد يُحسب من أول بيع له، وبحد أدنى أسبوع
    first = min(sold[0], max(len(series) - 7, 0))
    values = series.to_numpy()[first:]
    normal = values[~in_season[first:]]
    recent = (normal if len(normal) >= 7 else values)[-days:]
    return max(float(recent.mean()), 0.0), float(recent.std())


def ramadan_factors(daily: pd.DataFrame, category: pd.Series) -> pd.Series:
    """كم يتضاعف بيع كل صنف في موسم رمضان، من آخر موسم مكتمل في البيانات."""
    ones = pd.Series(1.0, index=daily.columns)
    first, last = daily.index[0], daily.index[-1]
    complete = [
        (pd.Timestamp(a), pd.Timestamp(b)) for a, b in seasons_between(first.date(), last.date())
        if pd.Timestamp(b) <= last and pd.Timestamp(a) - first >= pd.Timedelta(days=28)
    ]
    if not complete:
        return ones
    start, end = complete[-1]
    season = daily.loc[start:end]
    before = daily.loc[max(first, start - pd.Timedelta(days=56)):start - pd.Timedelta(days=1)]

    def ratio(s_units, b_units):
        return (s_units / len(season)) / (b_units / len(before))

    s_sum, b_sum = season.sum(), before.sum()
    s_cat, b_cat = s_sum.groupby(category).sum(), b_sum.groupby(category).sum()
    for code in daily.columns:
        cat = category[code]
        if s_sum[code] >= 30 and b_sum[code] >= 30:
            ones[code] = ratio(s_sum[code], b_sum[code])
        elif s_cat.get(cat, 0) >= 30 and b_cat.get(cat, 0) >= 30:
            ones[code] = ratio(s_cat[cat], b_cat[cat])
    return ones.clip(0.3, 4.0)


# ---------------------------------------------------------------- القرارات
def round_order(qty: float, moq: float, pack: float) -> int:
    pack = max(pack, 1)
    return int(math.ceil(max(qty, moq) / pack - EPS) * pack)


def clearance_action(uplift: float, days_left: int) -> str:
    if days_left <= 0:
        return "تجاوز حد البيع للمتاجر: إرجاع للمورد أو بيع مباشر أو تبرع"
    if uplift <= 1.3:
        return "أولوية للمندوبين هذا الأسبوع"
    if uplift <= 2:
        return "خصم كمية لأكبر العملاء"
    if uplift <= 4:
        return "خصم كبير أو حزمة مع صنف سريع"
    return "تفاوض على إرجاعه للمورد، أو تصفية"


@dataclass
class Result:
    as_of: pd.Timestamp
    settings: Settings
    items: pd.DataFrame      # صف لكل صنف مع قرار الشراء
    clearance: pd.DataFrame  # صف لكل دفعة لن تُباع كاملة
    expired: pd.DataFrame    # دفعات منتهية فعلًا
    curves: dict[str, pd.DataFrame]
    season: tuple[date, date] | None

    @property
    def orders(self) -> pd.DataFrame:
        return self.items[self.items["status"] != OK]


def analyze(data: dict[str, pd.DataFrame], as_of: pd.Timestamp, settings: Settings | None = None) -> Result:
    cfg = settings or Settings()
    as_of = pd.Timestamp(as_of).normalize()
    items = data["items"].set_index("code")
    codes = list(items.index)
    daily = daily_sales(data["sales"], codes, as_of)
    past_season = season_mask(daily.index) if cfg.use_ramadan else np.zeros(len(daily), dtype=bool)
    factors = ramadan_factors(daily, items["category"]) if cfg.use_ramadan else pd.Series(1.0, index=codes)

    longest = int(items["lead_time"].max()) + cfg.coverage_days + REVIEW_DAYS
    horizon = max(cfg.expiry_horizon, longest) + 1
    future = pd.date_range(as_of + pd.Timedelta(days=1), periods=horizon, freq="D")
    future_season = season_mask(future) if cfg.use_ramadan else np.zeros(horizon, dtype=bool)

    stock_by_code = dict(tuple(data["stock"].groupby("code")))
    po_by_code = dict(tuple(data["orders"].groupby("code")))
    rows, clear, expired, curves = [], [], [], {}

    for code, it in items.iterrows():
        mean, std = baseline(daily[code], past_season, cfg.baseline_days)
        demand = np.where(future_season, mean * factors[code], mean)
        batches: list[Batch] = []

        for b in stock_by_code.get(code, pd.DataFrame()).itertuples():
            if b.qty <= 0:
                continue
            if pd.isna(b.expiry):
                batches.append(Batch(b.qty, math.inf, label=b.batch))
                continue
            days = (b.expiry - as_of).days
            if days <= 0:
                expired.append({"code": code, "name": it["name"], "batch": b.batch, "expiry": b.expiry,
                                "qty": b.qty, "value": b.qty * it["cost"]})
                continue
            batches.append(Batch(b.qty, days - it["min_life"], label=b.batch, expiry=b.expiry))
        on_hand = sum(b.qty for b in batches)

        incoming = 0.0
        for p in po_by_code.get(code, pd.DataFrame()).itertuples():
            # أمر متأخر عن موعده: نفترض وصوله غدًا
            arrive = max((p.arrival - as_of).days, 0)
            life = it["shelf_life"]
            until = math.inf if pd.isna(life) else arrive + life - it["min_life"]
            batches.append(Batch(p.qty, until, available_from=arrive, on_hand=False))
            incoming += p.qty

        sim = simulate(batches, demand)
        lead = int(it["lead_time"])
        safety = SAFETY_Z[cfg.service_level] * std * math.sqrt(lead + REVIEW_DAYS)
        cover = sim.cover_days

        # لا نشتري أكثر مما يُباع قبل انتهاء صلاحيته
        coverage = cfg.coverage_days
        if not pd.isna(it["shelf_life"]):
            coverage = max(1, min(coverage, int(it["shelf_life"] - it["min_life"])))

        qty, note, status = 0, "", OK
        gap = float(sim.unmet[:lead].sum())
        if mean > 0:
            if cover is not None and cover < lead:
                status = URGENT
            elif (cover is not None and cover < lead + REVIEW_DAYS) or sim.stock[:lead + REVIEW_DAYS].min() < safety:
                status = ORDER
            if status != OK:
                end = lead + coverage
                need = sim.unmet[lead:end].sum() + safety - sim.stock[end - 1]
                if need > EPS:
                    qty = round_order(need, it["moq"], it["pack"])
                    if qty > 2 * need:
                        note = "الحد الأدنى للطلب أكبر من ضعف الحاجة: فاوض المورد"
                    elif status == URGENT:
                        note = "اطلب توريدًا مستعجلًا"
                elif status == URGENT:
                    note = "عجّل وصول أمر الشراء المفتوح"
                else:
                    status = OK

        rows.append({
            "code": code, "name": it["name"], "category": it["category"], "supplier": it["supplier"],
            "status": status, "on_hand": on_hand, "incoming": incoming, "daily": mean,
            "ramadan_factor": factors[code], "cover": cover, "lead_time": lead,
            "order_qty": qty, "order_value": qty * it["cost"], "lost_sales": gap * it["price"], "note": note,
        })
        curves[code] = pd.DataFrame({"date": future, "stock": sim.stock, "demand": demand})

        for i, lost in sim.waste.items():
            b = batches[i]
            days_left = 0 if b.expiry is None else (b.expiry - as_of).days
            if not b.on_hand or days_left > cfg.expiry_horizon or lost < 1:
                continue
            sold = sim.sold[i]
            uplift = (sold + lost) / sold if sold > EPS else math.inf
            clear.append({
                "code": code, "name": it["name"], "batch": b.label, "expiry": b.expiry,
                "sell_days": max(int(b.sell_until), 0), "qty": b.qty, "excess": lost,
                "value": lost * it["cost"], "uplift": uplift,
                "max_discount": max(0.0, 1 - it["cost"] / it["price"]) if it["price"] > 0 else 0.0,
                "action": clearance_action(uplift, int(b.sell_until)),
            })

    rank = {URGENT: 0, ORDER: 1, OK: 2}
    items_df = pd.DataFrame(rows)
    items_df = items_df.sort_values(["status", "lost_sales", "order_value"], ascending=[True, False, False],
                                    key=lambda c: c.map(rank) if c.name == "status" else c, ignore_index=True)
    clear_df = pd.DataFrame(clear, columns=["code", "name", "batch", "expiry", "sell_days", "qty", "excess",
                                            "value", "uplift", "max_discount", "action"])
    expired_df = pd.DataFrame(expired, columns=["code", "name", "batch", "expiry", "qty", "value"])
    upcoming = seasons_between(future[0].date(), future[-1].date()) if cfg.use_ramadan else []
    return Result(as_of, cfg, items_df,
                  clear_df.sort_values("value", ascending=False, ignore_index=True),
                  expired_df.sort_values("value", ascending=False, ignore_index=True),
                  curves, upcoming[0] if upcoming else None)
