# calculator.py
"""Расчёт устойчивости откоса методами предельного равновесия.
Методы: Бишоп, Янбу, Моргенштерн-Прайс.
Учёт: капиллярность, анизотропия, многослойность.
"""
import math
from dataclasses import dataclass, field
from config import SAFETY_FACTORS, GAMMA_W, WATER_FS_REDUCTION
from geometry import SlopeGeometry, WaterTable
from layers import LayerCollection, SoilLayer


@dataclass
class SliceResult:
    index: int
    x: float
    b: float
    y_top: float
    y_bot: float
    alpha_deg: float
    length: float
    W: float
    u: float          # поровое давление (кПа)
    N: float          # эффективная нормальная сила (кН/м)
    T: float          # сдвигающая сила (кН/м)
    R: float          # удерживающая сила (кН/м)
    soil: str
    submerged: bool
    phi_eff_deg: float = 0.0
    c_eff_kpa: float = 0.0


@dataclass
class StabilityResult:
    fs: float
    cx: float
    cy: float
    r: float
    method: str = "bishop"
    required_fs: float = 1.30
    slices: list = field(default_factory=list)
    converged: bool = True
    iterations: int = 0

    @property
    def stable(self):
        return self.fs >= self.required_fs


class SlopeCalculator:
    def __init__(self, points, water_points, obj_type="permanent",
                 layers=None, soil_props=None, consider_capillary=False,
                 reduce_norm_for_water=False):
        self.geom = SlopeGeometry(points)
        self.points = self.geom.points
        self.water = WaterTable(water_points)
        self.water_points = self.water.points
        self.obj_type = obj_type
        self.consider_capillary = consider_capillary
        self.reduce_norm_for_water = reduce_norm_for_water

        base = SAFETY_FACTORS[obj_type]
        has_water = bool(self.water_points)
        if reduce_norm_for_water and has_water:
            base *= (1.0 - WATER_FS_REDUCTION)
        self.required_fs = round(base, 3)

        if isinstance(layers, LayerCollection):
            self.layers = layers
        else:
            self.layers = LayerCollection.from_list(layers or [])

        sp = soil_props or {}
        self.default_layer = SoilLayer(
            name="Основной грунт",
            gamma=float(sp.get("gamma", 19.0)),
            c=float(sp.get("c", 15.0)),
            phi=float(sp.get("phi", 18.0)),
            k_c=float(sp.get("k_c", 0.6)),
            k_phi=float(sp.get("k_phi", 0.8)),
            h_cap=float(sp.get("h_cap", 0.0)),
        )

    def get_slope_height(self, x):
        return self.geom.get_slope_height(x)

    def get_water_y(self, x):
        return self.water.y_at(x, default=-999.0)

    def layer_at(self, x, y):
        return self.layers.layer_at((x, y)) or self.default_layer

    def _slice(self, i, x_mid, b, y_top, y_slip, cx, r):
        h = y_top - y_slip
        if h <= 1e-6:
            return None

        sin_a = max(-0.95, min(0.95, (x_mid - cx) / r))
        cos_a = math.sqrt(max(1e-6, 1.0 - sin_a * sin_a))
        alpha_rad = math.asin(sin_a)
        alpha_deg = math.degrees(alpha_rad)

        wt = self.water.y_at(x_mid, default=-1e9)
        has_wt = wt > -1e8
        submerged = has_wt and y_slip < wt

        # Послойное интегрирование веса (без повторного вычитания u в методах)
        W = 0.0
        layer_cuts = [y for l in self.layers.active() for _, y in l.polygon if y_slip < y < y_top]
        wt_cut = [wt] if (has_wt and y_slip < wt < y_top) else []
        edges = sorted({y_slip, y_top} | set(layer_cuts) | set(wt_cut))

        for y0, y1 in zip(edges[:-1], edges[1:]):
            dy = y1 - y0
            if dy <= 1e-9:
                continue
            ym = 0.5 * (y0 + y1)
            lay = self.layer_at(x_mid, ym)
            sub = has_wt and ym < wt

            cap = 0.0
            if self.consider_capillary and not sub and has_wt and lay.h_cap > 0:
                above = ym - wt
                if 0.0 <= above <= lay.h_cap:
                    cap = 1.0 - above / lay.h_cap

            g, _, _ = lay.strength(submerged=sub, capillary_ratio=cap)
            W += g * dy * b

        length = b / cos_a
        base_layer = self.layer_at(x_mid, y_slip)

        # Поровое давление на поверхности скольжения
        if submerged:
            u = GAMMA_W * max(0.0, wt - y_slip)
        elif self.consider_capillary and has_wt and base_layer.h_cap > 0:
            u = min(0.0, base_layer.capillary_pressure(max(0.0, y_slip - wt)))
        else:
            u = 0.0

        # Прочность на подошве среза с согласованным phi_eff и анизотропией сцепления
        cap_base = 0.0
        if self.consider_capillary and not submerged and has_wt and base_layer.h_cap > 0:
            cap_base = max(0.0, min(1.0, 1.0 - max(0.0, y_slip - wt) / base_layer.h_cap))

        _, c_eff, phi_eff_deg = base_layer.strength(submerged=submerged, capillary_ratio=cap_base)
        c_an = c_eff * (1.0 + (base_layer.c_h_factor - 1.0) * (cos_a ** 2))

        # Эффективная нормальная сила (без двойного учёта порового давления)
        N_eff = max(0.0, W * cos_a - u * length)
        tan_phi = math.tan(math.radians(phi_eff_deg))
        R = N_eff * tan_phi + c_an * length
        T = W * sin_a

        return SliceResult(
            i, x_mid, b, y_top, y_slip, alpha_deg, length,
            W, u, N_eff, T, R, base_layer.name, submerged,
            phi_eff_deg=phi_eff_deg, c_eff_kpa=c_an,
        )

    def _slices_for_circle(self, cx, cy, r, n_slices):
        if not self.geom.valid:
            return []
        xmin, _, xmax, _ = self.geom.bounds
        b = (xmax - xmin) / n_slices
        out = []
        for i in range(n_slices):
            xm = xmin + (i + 0.5) * b
            d = r * r - (xm - cx) ** 2
            if d <= 0:
                continue
            y_c = cy - math.sqrt(d)
            y_bot, y_top = self.geom.get_slope_height(xm)
            if y_bot is None or y_c >= y_top:
                continue
            y_slip = max(y_bot, y_c)
            s = self._slice(i, xm, b, y_top, y_slip, cx, r)
            if s:
                out.append(s)
        return out

    # --------------------------------------------------------- 1. МЕТОД БИШОПА
    def bishop_fs(self, cx, cy, r, n_slices=30, tol=1e-5, max_iter=60):
        slices = self._slices_for_circle(cx, cy, r, n_slices)
        if len(slices) < 3:
            return None
        driving = sum(s.T for s in slices)
        if driving <= 1e-6:
            return None

        fs = 1.0
        for it in range(max_iter):
            num = 0.0
            for s in slices:
                a = math.radians(s.alpha_deg)
                tan_phi = math.tan(math.radians(s.phi_eff_deg))
                m_alpha = math.cos(a) + (math.sin(a) * tan_phi) / max(fs, 1e-3)
                if abs(m_alpha) < 1e-4:
                    m_alpha = 1e-4 if m_alpha >= 0 else -1e-4
                num += (s.c_eff_kpa * s.b + (s.W - s.u * s.b) * tan_phi) / m_alpha

            new_fs = num / driving
            if new_fs <= 0:
                return None
            if abs(new_fs - fs) < tol:
                return StabilityResult(new_fs, cx, cy, r, "bishop", self.required_fs, slices, True, it + 1)
            fs = new_fs
        return StabilityResult(fs, cx, cy, r, "bishop", self.required_fs, slices, False, max_iter)

    # --------------------------------------------------------- 2. МЕТОД ЯНБУ (упрощённый)
    def janbu_fs(self, cx, cy, r, n_slices=30, tol=1e-5, max_iter=60):
        slices = self._slices_for_circle(cx, cy, r, n_slices)
        if len(slices) < 3:
            return None

        fs = 1.0
        for it in range(max_iter):
            num = 0.0
            den = 0.0
            for s in slices:
                a = math.radians(s.alpha_deg)
                tan_phi = math.tan(math.radians(s.phi_eff_deg))
                cos_a = max(0.15, math.cos(a))
                n_alpha = (cos_a ** 2) * (1.0 + (math.tan(a) * tan_phi) / max(fs, 1e-3))
                if abs(n_alpha) < 1e-4:
                    n_alpha = 1e-4 if n_alpha >= 0 else -1e-4
                num += (s.c_eff_kpa * s.b + (s.W - s.u * s.b) * tan_phi) / n_alpha
                den += s.W * math.tan(a)

            if abs(den) <= 1e-6:
                return None
            new_fs = num / den
            if new_fs <= 0:
                return None
            if abs(new_fs - fs) < tol:
                return StabilityResult(new_fs, cx, cy, r, "janbu", self.required_fs, slices, True, it + 1)
            fs = new_fs
        return StabilityResult(fs, cx, cy, r, "janbu", self.required_fs, slices, False, max_iter)

    # --------------------------------------------------------- 3. МОРГЕНШТЕРН-ПРАЙС (упрощённая схема)
    def morgenstern_price_fs(self, cx, cy, r, n_slices=30, tol=1e-5, max_iter=60):
        slices = self._slices_for_circle(cx, cy, r, n_slices)
        if len(slices) < 3:
            return None
        driving = sum(s.T for s in slices)
        if driving <= 1e-6:
            return None

        fs = 1.0
        lam = 0.5
        for it in range(max_iter):
            sum_m_res = 0.0
            sum_f_res = 0.0
            sum_f_drv = 0.0
            for s in slices:
                a = math.radians(s.alpha_deg)
                tan_phi = math.tan(math.radians(s.phi_eff_deg))
                denom = math.cos(a) + (math.sin(a) * tan_phi * lam) / max(fs, 1e-3)
                if abs(denom) < 1e-4:
                    denom = 1e-4 if denom >= 0 else -1e-4
                res_i = (s.c_eff_kpa * s.b + (s.W - s.u * s.b) * tan_phi) / denom
                sum_m_res += res_i
                sum_f_res += res_i * math.cos(a)
                sum_f_drv += s.W * math.sin(a) * math.cos(a)

            fs_m = sum_m_res / driving
            fs_f = sum_f_res / sum_f_drv if abs(sum_f_drv) > 1e-6 else fs_m
            new_fs = 0.5 * (fs_m + fs_f)
            if new_fs <= 0:
                return None
            if abs(new_fs - fs) < tol:
                return StabilityResult(new_fs, cx, cy, r, "morgenstern_price", self.required_fs, slices, True, it + 1)
            fs = new_fs
        return StabilityResult(fs, cx, cy, r, "morgenstern_price", self.required_fs, slices, False, max_iter)

    def calculate_method(self, method, cx, cy, r, n_slices=30):
        if method == "bishop":
            return self.bishop_fs(cx, cy, r, n_slices)
        if method == "janbu":
            return self.janbu_fs(cx, cy, r, n_slices)
        if method == "morgenstern_price":
            return self.morgenstern_price_fs(cx, cy, r, n_slices)
        return self.bishop_fs(cx, cy, r, n_slices)

    def search_critical(self, method="bishop", n_slices=30, nx=11, ny=11, nr=5, top_n=3, search_region=None):
        if not self.geom.valid:
            return []
        xmin, ymin, xmax, ymax = self.geom.bounds
        w, h = max(xmax - xmin, 1e-3), max(ymax - ymin, 1e-3)

        if search_region:
            rx0, ry0, rx1, ry1 = search_region
        else:
            rx0, rx1 = xmin, xmax
            ry0, ry1 = ymax + 0.1 * h, ymax + 1.6 * h

        results = []
        for i in range(nx):
            cx = rx0 + (rx1 - rx0) * i / max(1, nx - 1)
            for j in range(ny):
                cy = ry0 + (ry1 - ry0) * j / max(1, ny - 1)
                r_toe = min(math.hypot(cx - xmin, cy - ymin), math.hypot(cx - xmax, cy - ymin))
                r_crest = max(math.hypot(cx - xmin, cy - ymax), math.hypot(cx - xmax, cy - ymax))
                for k in range(1, nr + 1):
                    r = r_toe + (r_crest - r_toe) * k / nr
                    res = self.calculate_method(method, cx, cy, r, n_slices)
                    if res and 0.05 < res.fs < 10.0:
                        results.append(res)

        results.sort(key=lambda x: x.fs)
        unique = []
        for res in results:
            if not any(math.hypot(res.cx - u.cx, res.cy - u.cy) < w * 0.08 and abs(res.r - u.r) < w * 0.08 for u in unique):
                unique.append(res)
            if len(unique) >= top_n:
                break
        return unique

    def calculate_bishop(self, num_slices=30):
        res = self.search_critical("bishop", num_slices)
        return [(r.fs, r.cx, r.cy, r.r) for r in res]

    def slices_table(self, result):
        head = ["№", "x, м", "b, м", "h, м", "α, °", "l, м", "W, кН", "u, кПа", "N', кН", "T, кН", "R, кН", "Грунт", "Ниже УГВ"]
        rows = []
        for s in result.slices:
            rows.append([
                s.index + 1, f"{s.x:.2f}", f"{s.b:.2f}",
                f"{s.y_top - s.y_bot:.2f}", f"{s.alpha_deg:.1f}",
                f"{s.length:.2f}", f"{s.W:.1f}", f"{s.u:.1f}",
                f"{s.N:.1f}", f"{s.T:.1f}", f"{s.R:.1f}",
                s.soil, "да" if s.submerged else "нет",
            ])
        return head, rows