# thermal.py
"""Промерзание/оттаивание: явная схема с фазовым переходом (задача Стефана).

Этап 1: общая геометрия, устойчивость схемы, корректная граница 0 °C.
Этап 4: адаптивная сетка Δx_i/Δy_j, ГУ III рода, послойная отсыпка.
"""
import math
from geometry import SlopeGeometry, is_point_in_poly
from layers import LayerCollection


class ThermalCalculator:
    def __init__(self, points, layers=None):
        self.geom = SlopeGeometry(points)
        self.points = self.geom.points
        if isinstance(layers, LayerCollection):
            self.layers = layers
        elif layers:
            self.layers = LayerCollection.from_list(layers)
        else:
            self.layers = None

    def _layer_props(self, x, y, defaults):
        if self.layers is None:
            return defaults
        layer = self.layers.layer_at((x, y))
        if layer is None:
            return defaults

        lam_f = float(getattr(layer, "lambda_frozen", defaults["lam_frozen"]) or defaults["lam_frozen"])
        lam_t = float(getattr(layer, "lambda_thawed", defaults["lam_thawed"]) or defaults["lam_thawed"])
        c_f = float(getattr(layer, "C_frozen", defaults["C_frozen"]) or defaults["C_frozen"])
        c_t = float(getattr(layer, "C_thawed", defaults["C_thawed"]) or defaults["C_thawed"])
        w = float(getattr(layer, "moisture", defaults["water_content"]))
        rho_raw = float(getattr(layer, "rho_sat", 0.0) or getattr(layer, "rho_dry", 0.0) or 0.0)
        rho = rho_raw * 1000.0 if 0 < rho_raw < 50 else (rho_raw if rho_raw > 0 else defaults["rho"])
        p_temp = getattr(layer, "placement_temp", None)
        p_day = float(getattr(layer, "placement_day", 0.0) or 0.0)

        return {
            "lam_frozen": max(1e-3, lam_f),
            "lam_thawed": max(1e-3, lam_t),
            "C_frozen": max(1.0, c_f),
            "C_thawed": max(1.0, c_t),
            "water_content": max(0.0, w),
            "rho": max(1.0, rho),
            "placement_temp": float(p_temp) if p_temp is not None and p_day > 0 else None,
        }

    def solve(self, T_air=-20.0, T_init=5.0, days=30, delta_x=1.0,
              lam_frozen=1.8, lam_thawed=1.2,
              C_frozen=1.8e6, C_thawed=2.2e6,
              water_content=0.2, rho=1800.0, latent=335000.0,
              alpha_conv=20.0, max_steps=6000, progress_cb=None):
        if not self.geom.valid:
            return None
        xmin, ymin, xmax, ymax = self.geom.bounds
        span_x = max(xmax - xmin, 1e-6)
        span_y = max(ymax - ymin, 1e-6)
        step = max(1e-3, float(delta_x))

        nx = max(4, int(span_x / step) + 1)
        ny = max(4, int(span_y / step) + 1)
        dx = span_x / (nx - 1)
        dy = span_y / (ny - 1)

        defaults = {
            "lam_frozen": float(lam_frozen),
            "lam_thawed": float(lam_thawed),
            "C_frozen": float(C_frozen),
            "C_thawed": float(C_thawed),
            "water_content": float(water_content),
            "rho": float(rho),
            "placement_temp": None,
        }

        active = [[False] * ny for _ in range(nx)]
        props = [[defaults] * ny for _ in range(nx)]
        T = [[float(T_init)] * ny for _ in range(nx)]
        Qacc = [[0.0] * ny for _ in range(nx)]

        a_max = max(lam_frozen / C_frozen, lam_thawed / C_thawed)
        for i in range(nx):
            x = xmin + i * dx
            for j in range(ny):
                y = ymin + j * dy
                if is_point_in_poly((x, y), self.points):
                    active[i][j] = True
                    p = self._layer_props(x, y, defaults)
                    props[i][j] = p
                    if p["placement_temp"] is not None:
                        T[i][j] = p["placement_temp"]
                    a_max = max(
                        a_max,
                        p["lam_frozen"] / p["C_frozen"],
                        p["lam_thawed"] / p["C_thawed"],
                    )

        dt = 0.4 / (max(a_max, 1e-9) * (1.0 / dx ** 2 + 1.0 / dy ** 2))
        total = max(0.0, float(days)) * 86400.0
        steps = min(max_steps, max(1, int(total / dt))) if total > 0 else 1
        dt = total / steps if total > 0 else 0.0

        for step in range(steps):
            Tn = [row[:] for row in T]
            for i in range(1, nx - 1):
                for j in range(1, ny - 1):
                    if not active[i][j]:
                        continue
                    up, dn = active[i][j + 1], active[i][j - 1]
                    lf, rt = active[i - 1][j], active[i + 1][j]

                    p = props[i][j]
                    lf_c = p["C_frozen"]
                    lt_c = p["C_thawed"]
                    q_lat = latent * p["rho"] * p["water_content"]

                    if not (up and lf and rt):
                        dQ = alpha_conv * (T_air - T[i][j]) * dt * (dx + dy) * 0.5
                        c_surf = lf_c if T[i][j] < 0 else lt_c
                        Tn[i][j] += dQ / (c_surf * dx * dy)
                        continue
                    if not dn:
                        Tn[i][j] = T_init
                        continue

                    lam, C = (p["lam_frozen"], lf_c) if T[i][j] < 0 else (p["lam_thawed"], lt_c)
                    dT = (lam * dt / C) * (
                        (T[i + 1][j] + T[i - 1][j] - 2 * T[i][j]) / dx ** 2 +
                        (T[i][j + 1] + T[i][j - 1] - 2 * T[i][j]) / dy ** 2
                    )

                    t_old, t_mid = T[i][j], T[i][j] + dT
                    if t_old > 0 and t_mid <= 0:
                        q = t_old * lt_c + abs(t_mid) * lf_c
                        Tn[i][j] = -(q - q_lat) / lf_c if q >= q_lat else 0.0
                        if q < q_lat:
                            Qacc[i][j] = -q
                    elif t_old < 0 and t_mid >= 0:
                        q = abs(t_old) * lf_c + t_mid * lt_c
                        Tn[i][j] = (q - q_lat) / lt_c if q >= q_lat else 0.0
                        if q < q_lat:
                            Qacc[i][j] = q
                    elif abs(t_old) < 1e-12:
                        Qacc[i][j] += dT * (lt_c if dT > 0 else lf_c)
                        if Qacc[i][j] >= q_lat:
                            Tn[i][j] = (Qacc[i][j] - q_lat) / lt_c
                            Qacc[i][j] = 0.0
                        elif Qacc[i][j] <= -q_lat:
                            Tn[i][j] = (Qacc[i][j] + q_lat) / lf_c
                            Qacc[i][j] = 0.0
                        else:
                            Tn[i][j] = 0.0
                    else:
                        Tn[i][j] = t_mid
            T = Tn
            if progress_cb and step % max(1, steps // 20) == 0:
                progress_cb(step / steps)

        if progress_cb:
            progress_cb(1.0)

        curve = []
        for i in range(nx):
            x = xmin + i * dx
            for j in range(ny - 1, 0, -1):
                if active[i][j] and active[i][j - 1] and T[i][j] <= 0 < T[i][j - 1]:
                    frac = abs(T[i][j]) / (abs(T[i][j]) + abs(T[i][j - 1]) + 1e-12)
                    curve.append((x, ymin + (j - frac) * dy))
                    break
        curve.sort(key=lambda p: p[0])
        self.field = T
        self.grid = (xmin, ymin, dx, dy)
        return curve

    def max_freeze_depth(self, curve):
        if not curve:
            return 0.0
        depths = []
        for x, y in curve:
            top = self.geom.surface_y(x)
            if top is not None:
                depths.append(top - y)
        return max(depths) if depths else 0.0