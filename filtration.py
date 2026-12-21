# filtration.py
"""Расчёт фильтрации методом конечных элементов (Q1-сетка на прямоугольниках с обрезкой)."""
from dataclasses import dataclass, field
import math
import numpy as np

from geometry import SlopeGeometry, WaterTable, distance_to_segment
from layers import LayerCollection


@dataclass
class BoundaryCondition:
    kind: str = "head"          # head | seepage | water_level | impermeable
    value: float = 0.0          # напор в м от низа
    segment: tuple = field(default_factory=tuple)  # ((x1, y1), (x2, y2))
    label: str = ""

    def to_dict(self):
        return {
            "kind": self.kind,
            "value": float(self.value),
            "segment": [list(p) for p in self.segment] if self.segment else [],
            "label": self.label,
        }

    @classmethod
    def from_dict(cls, d):
        seg = d.get("segment") or []
        seg_t = tuple(tuple(map(float, p)) for p in seg[:2]) if len(seg) >= 2 else ()
        return cls(
            kind=d.get("kind", "head"),
            value=float(d.get("value", 0.0)),
            segment=seg_t,
            label=d.get("label", ""),
        )


@dataclass
class DrainageZone:
    """Круговой/зональный дренаж: режим 1 — ламинарный, 2 — турбулентный."""
    x: float
    y: float
    radius: float = 1.0
    mode: str = "laminar"       # "laminar" | "turbulent"
    head: float = -1.0          # фиксированный напор (м от низа), если задан >= 0
    conductivity: float = 1.0   # коэффициент усиления/дренирования
    beta_turb: float = 0.35     # параметр нелинейности Форхгеймера для турбулентного режима

    def to_dict(self):
        return {
            "x": float(self.x),
            "y": float(self.y),
            "radius": float(self.radius),
            "mode": self.mode,
            "head": float(self.head),
            "conductivity": float(self.conductivity),
            "beta_turb": float(self.beta_turb),
        }

    @classmethod
    def from_dict(cls, d):
        mode_raw = d.get("mode", "laminar")
        if mode_raw in (1, "1", "laminar", "ламинарный"):
            mode = "laminar"
        elif mode_raw in (2, "2", "turbulent", "турбулентный"):
            mode = "turbulent"
        else:
            mode = "laminar"
        return cls(
            x=float(d.get("x", 0.0)),
            y=float(d.get("y", 0.0)),
            radius=max(1e-3, float(d.get("radius", 1.0))),
            mode=mode,
            head=float(d.get("head", -1.0)),
            conductivity=max(1e-3, float(d.get("conductivity", 1.0))),
            beta_turb=max(0.0, float(d.get("beta_turb", 0.35))),
        )


@dataclass
class FiltrationResult:
    nodes: np.ndarray
    elements: np.ndarray
    heads: np.ndarray
    velocities: np.ndarray
    depression: list
    equipotentials: list
    streamlines: list
    seepage_segments: list
    discharge: dict
    point_discharges: list
    iterations: int
    curve_residual: float
    head_residual: float
    converged: bool
    warnings: list = field(default_factory=list)
    anisotropic: bool = False

    def vectors_for_canvas(self):
        centers = []
        vx, vy, mags = [], [], []
        if len(self.elements) == 0 or len(self.velocities) == 0:
            return centers, vx, vy, mags
        vmax = max(float(np.max(np.linalg.norm(self.velocities, axis=1))), 1e-9)
        for elem, vel in zip(self.elements, self.velocities):
            pts = self.nodes[elem]
            cx = float(np.mean(pts[:, 0]))
            cy = float(np.mean(pts[:, 1]))
            speed = float(math.hypot(vel[0], vel[1]))
            centers.append((cx, cy))
            vx.append(float(vel[0]) / vmax)
            vy.append(float(vel[1]) / vmax)
            mags.append(speed)
        return centers, vx, vy, mags


class FEMFiltrationSolver:
    def __init__(self, geom, layers, settings=None):
        self.geom = geom
        self.layers = layers if isinstance(layers, LayerCollection) else LayerCollection.from_list(layers or [])
        self.settings = dict(settings or {})
        self.nodes = None
        self.elements = None
        self.heads = None
        self.velocities = None
        self.head_residual = 0.0
        self.bc_list = []
        self.drains = []

    @staticmethod
    def _point_near_segment(pt, p1, p2, tol):
        return distance_to_segment(pt, p1, p2) <= tol

    def _build_grid(self, ppm):
        xmin, ymin, xmax, ymax = self.geom.bounds
        span_x = max(xmax - xmin, 1e-3)
        span_y = max(ymax - ymin, 1e-3)
        nx = max(6, min(90, int(round(span_x * ppm)) + 1))
        ny = max(6, min(90, int(round(span_y * ppm)) + 1))
        xs = np.linspace(xmin, xmax, nx)
        ys = np.linspace(ymin, ymax, ny)

        nodes = np.array([(x, y) for y in ys for x in xs], dtype=float)
        elements = []
        active_nodes = np.zeros(len(nodes), dtype=bool)
        for idx, (x, y) in enumerate(nodes):
            active_nodes[idx] = self.geom.contains((float(x), float(y))) or (
                abs(y - ymin) < 1e-6 and xmin - 1e-6 <= x <= xmax + 1e-6
            )

        for j in range(ny - 1):
            for i in range(nx - 1):
                n0 = j * nx + i
                n1 = n0 + 1
                n2 = n0 + nx + 1
                n3 = n0 + nx
                quad = (n0, n1, n2, n3)
                cx = float(np.mean(nodes[list(quad), 0]))
                cy = float(np.mean(nodes[list(quad), 1]))
                if self.geom.contains((cx, cy)):
                    elements.append(quad)
                    for k in quad:
                        active_nodes[k] = True

        self.nodes = nodes
        self.elements = np.array(elements, dtype=int) if elements else np.zeros((0, 4), dtype=int)
        return xs, ys, active_nodes

    def _layer_k(self, x, y):
        lay = self.layers.layer_at((x, y))
        if lay is None:
            return 0.05, 0.02, 0.0
        kxx, kzz, kxz = lay.k_tensor()
        return max(0.0, float(kxx)), max(0.0, float(kzz)), float(kxz)

    def _drain_factor_at(self, x, y, grad_mag):
        factor = 1.0
        for d in self.drains:
            dist = math.hypot(x - d.x, y - d.y)
            if dist <= d.radius:
                if d.mode == "laminar":
                    factor = max(factor, d.conductivity)
                else:
                    turb_damp = 1.0 / (1.0 + d.beta_turb * max(0.0, grad_mag))
                    factor = max(factor, d.conductivity * turb_damp)
        return factor

    def _collect_dirichlet(self, xs, ys, active_nodes, bc, wt, dep_y_fn):
        xmin, ymin, xmax, ymax = self.geom.bounds
        tol_x = (xs[1] - xs[0]) * 0.6 if len(xs) > 1 else 0.25
        tol_y = (ys[1] - ys[0]) * 0.6 if len(ys) > 1 else 0.25
        fixed = {}

        left_h = bc.get("left_head")
        right_h = bc.get("right_head")
        right_seepage = bool(bc.get("right_seepage", False))

        for idx, (x, y) in enumerate(self.nodes):
            if not active_nodes[idx]:
                continue
            if left_h is not None and abs(x - xmin) <= tol_x:
                top_y = self.geom.surface_y(float(x))
                if top_y is None or y <= ymin + float(left_h) + tol_y * 0.5:
                    fixed[idx] = ymin + float(left_h)
            if right_h is not None and abs(x - xmax) <= tol_x:
                if y <= ymin + float(right_h) + tol_y * 0.5:
                    fixed[idx] = ymin + float(right_h)
            elif right_seepage and abs(x - xmax) <= tol_x:
                dep_r = dep_y_fn(float(x))
                if dep_r is not None and ymin <= y <= dep_r + tol_y * 0.5:
                    fixed[idx] = float(y)

        for d in self.drains:
            if d.head >= 0:
                for idx, (x, y) in enumerate(self.nodes):
                    if active_nodes[idx] and math.hypot(x - d.x, y - d.y) <= d.radius:
                        fixed[idx] = ymin + d.head

        tol_seg = max(tol_x, tol_y) * 1.4
        for b in self.bc_list:
            if not b.segment or len(b.segment) < 2:
                continue
            p1, p2 = b.segment[0], b.segment[1]
            for idx, (x, y) in enumerate(self.nodes):
                if not active_nodes[idx]:
                    continue
                if not self._point_near_segment((x, y), p1, p2, tol_seg):
                    continue
                if b.kind == "impermeable":
                    fixed.pop(idx, None)
                elif b.kind == "head":
                    fixed[idx] = ymin + float(b.value)
                elif b.kind == "seepage":
                    fixed[idx] = float(y)
                elif b.kind == "water_level":
                    wy = wt.y_at(float(x), default=ymin + float(b.value))
                    fixed[idx] = float(wy)

        if len(fixed) < 2:
            left_nodes = [i for i, (x, _) in enumerate(self.nodes) if active_nodes[i] and abs(x - xmin) <= tol_x]
            right_nodes = [i for i, (x, _) in enumerate(self.nodes) if active_nodes[i] and abs(x - xmax) <= tol_x]
            if left_nodes:
                fixed[left_nodes[0]] = ymin + (float(left_h) if left_h is not None else (ymax - ymin) * 0.7)
            if right_nodes:
                fixed[right_nodes[0]] = ymin + (float(right_h) if right_h is not None else 0.0)

        return fixed

    def _assemble_and_solve(self, fixed, active_nodes, prev_heads=None, grad_mags=None):
        n_nodes = len(self.nodes)
        K = np.zeros((n_nodes, n_nodes), dtype=float)
        rhs = np.zeros(n_nodes, dtype=float)

        gp = [-1.0 / math.sqrt(3.0), 1.0 / math.sqrt(3.0)]
        for e_idx, elem in enumerate(self.elements):
            pts = self.nodes[elem]
            x0, x1 = pts[0, 0], pts[1, 0]
            y0, y3 = pts[0, 1], pts[3, 1]
            hx = max(1e-6, abs(x1 - x0))
            hy = max(1e-6, abs(y3 - y0))
            cx, cy = float(np.mean(pts[:, 0])), float(np.mean(pts[:, 1]))
            kx, kz, _ = self._layer_k(cx, cy)
            g_mag = float(grad_mags[e_idx]) if grad_mags is not None and e_idx < len(grad_mags) else 0.0
            df = self._drain_factor_at(cx, cy, g_mag)
            kx *= df
            kz *= df

            Ke = np.zeros((4, 4), dtype=float)
            det_j = 0.25 * hx * hy
            for xi in gp:
                for eta in gp:
                    dN_dxi = 0.25 * np.array([-(1 - eta), (1 - eta), (1 + eta), -(1 + eta)])
                    dN_deta = 0.25 * np.array([-(1 - xi), -(1 + xi), (1 + xi), (1 - xi)])
                    dN_dx = dN_dxi * (2.0 / hx)
                    dN_dy = dN_deta * (2.0 / hy)
                    B = np.vstack([dN_dx, dN_dy])
                    D = np.array([[kx, 0.0], [0.0, kz]])
                    Ke += (B.T @ D @ B) * det_j

            for a in range(4):
                ia = elem[a]
                for b in range(4):
                    K[ia, elem[b]] += Ke[a, b]

        for i in range(n_nodes):
            if not active_nodes[i]:
                K[i, i] = 1.0
                rhs[i] = 0.0

        for idx, val in fixed.items():
            K[idx, :] = 0.0
            K[idx, idx] = 1.0
            rhs[idx] = float(val)

        heads = np.linalg.solve(K, rhs)

        velocities = np.zeros((len(self.elements), 2), dtype=float)
        grad_out = np.zeros(len(self.elements), dtype=float)
        for e_idx, elem in enumerate(self.elements):
            pts = self.nodes[elem]
            hx = max(1e-6, abs(pts[1, 0] - pts[0, 0]))
            hy = max(1e-6, abs(pts[3, 1] - pts[0, 1]))
            h = heads[elem]
            dh_dx = 0.5 * ((h[1] - h[0]) + (h[2] - h[3])) / hx
            dh_dy = 0.5 * ((h[3] - h[0]) + (h[2] - h[1])) / hy
            cx, cy = float(np.mean(pts[:, 0])), float(np.mean(pts[:, 1]))
            kx, kz, _ = self._layer_k(cx, cy)
            g_mag = math.hypot(dh_dx, dh_dy)
            df = self._drain_factor_at(cx, cy, g_mag)
            velocities[e_idx, 0] = -kx * df * dh_dx
            velocities[e_idx, 1] = -kz * df * dh_dy
            grad_out[e_idx] = g_mag

        return heads, velocities, grad_out

    def _find_water_slope_contact(self, wt, left_head_abs):
        """Находит левую точку соприкосновения уровня воды (УГВ или left_head) с грунтом."""
        xmin, _, xmax, _ = self.geom.bounds
        xs_sample = np.linspace(xmin, xmax, 200)
        for i in range(len(xs_sample) - 1):
            x0, x1 = float(xs_sample[i]), float(xs_sample[i + 1])
            top0 = self.geom.surface_y(x0)
            top1 = self.geom.surface_y(x1)
            if top0 is None or top1 is None:
                continue
            w0 = wt.y_at(x0, default=None)
            w1 = wt.y_at(x1, default=None)
            if w0 is None:
                w0 = left_head_abs
            if w1 is None:
                w1 = left_head_abs
            if w0 is None or w1 is None:
                continue

            d0 = w0 - top0
            d1 = w1 - top1
            if d0 >= -1e-6 and d1 <= 1e-6 and abs(d1 - d0) > 1e-9:
                t = max(0.0, min(1.0, d0 / (d0 - d1)))
                x_hit = x0 + t * (x1 - x0)
                y_hit = top0 + t * (top1 - top0)
                return (float(x_hit), float(y_hit))
            if abs(d0) <= 1e-3:
                return (float(x0), float(top0))

        start_y = wt.y_at(xmin, default=left_head_abs)
        if start_y is not None:
            top_l = self.geom.surface_y(xmin)
            if top_l is not None:
                return (float(xmin), min(float(start_y), float(top_l)))
        return None

    def _extract_depression(self, xs, heads, active_nodes, wt):
        xmin, ymin, xmax, ymax = self.geom.bounds
        ny = max(1, len(self.nodes) // max(1, len(xs)))
        nx = len(xs)
        H_grid = heads.reshape((ny, nx))
        curve = []

        left_head_abs = self.settings.get("left_head_abs")
        contact = self._find_water_slope_contact(wt, left_head_abs)
        x_start = contact[0] if contact is not None else xmin
        if contact is not None:
            curve.append(contact)

        for i, x in enumerate(xs):
            if x < x_start - 1e-6:
                continue
            bot_y, top_y = self.geom.get_slope_height(float(x))
            if bot_y is None or top_y is None:
                continue
            ys_col = self.nodes[i::nx, 1]
            h_col = H_grid[:, i]
            best_y = None
            best_diff = float("inf")
            for j in range(len(ys_col) - 1):
                y0, y1 = ys_col[j], ys_col[j + 1]
                h0, h1 = h_col[j], h_col[j + 1]
                d0, d1 = h0 - y0, h1 - y1
                if d0 * d1 <= 0 and abs(d1 - d0) > 1e-9:
                    t = abs(d0) / (abs(d0) + abs(d1))
                    best_y = y0 + t * (y1 - y0)
                    break
                diff = abs(d0)
                if diff < best_diff:
                    best_diff = diff
                    best_y = h0
            if best_y is not None:
                y_clamped = max(bot_y, min(top_y, float(best_y)))
                if not curve or abs(x - curve[-1][0]) > 1e-6:
                    curve.append((float(x), y_clamped))

        seep_segs = []
        if len(curve) >= 2:
            xr, yr = curve[-1]
            bot_r, _ = self.geom.get_slope_height(xr)
            if bot_r is not None and yr > bot_r + 0.05 and abs(xr - xmax) <= (xs[1] - xs[0]) * 1.5:
                seep_segs.append([(xr, bot_r), (xr, yr)])

        return curve, seep_segs

    def _extract_equipotentials(self, xs, heads, depression, levels=10):
        def dep_y(x):
            if not depression:
                return 1e9
            return float(np.interp(x, [p[0] for p in depression], [p[1] for p in depression]))

        h_min, h_max = float(np.min(heads)), float(np.max(heads))
        if abs(h_max - h_min) < 1e-6:
            return []

        levs = np.linspace(h_min, h_max, levels + 2)[1:-1]
        out = []
        for lev in levs:
            segs = []
            for elem in self.elements:
                pts = self.nodes[elem]
                hs = heads[elem]
                hit_pts = []
                for a in range(4):
                    b = (a + 1) % 4
                    ha, hb = hs[a], hs[b]
                    if (ha - lev) * (hb - lev) <= 0 and abs(hb - ha) > 1e-9:
                        t = (lev - ha) / (hb - ha)
                        px = pts[a, 0] + t * (pts[b, 0] - pts[a, 0])
                        py = pts[a, 1] + t * (pts[b, 1] - pts[a, 1])
                        if py <= dep_y(px) + 1e-3:
                            hit_pts.append((float(px), float(py)))
                if len(hit_pts) >= 2:
                    segs.append((hit_pts[0], hit_pts[1], lev))
            if segs:
                out.append((float(lev), segs))
        return out

    def _trace_streamlines(self, xs, depression, n_lines=6):
        if len(self.elements) == 0:
            return []
        xmin, ymin, xmax, ymax = self.geom.bounds
        centers, vx, vy, mags = self._elem_velocity_field()
        if not centers:
            return []

        c_arr = np.array(centers, dtype=float)
        v_arr = np.column_stack([vx, vy])

        lines = []
        y_start_top = depression[0][1] if depression else (ymin + 0.7 * (ymax - ymin))
        x_start = depression[0][0] if depression else xmin
        starts_y = np.linspace(ymin + 0.1 * (y_start_top - ymin), max(ymin + 0.2, y_start_top - 0.1), n_lines)

        step = max(0.15, (xmax - xmin) / 60.0)
        for sy in starts_y:
            x, y = float(x_start) + 0.05, float(sy)
            line = [(x, y)]
            for _ in range(180):
                dists = np.hypot(c_arr[:, 0] - x, c_arr[:, 1] - y)
                k = int(np.argmin(dists))
                if dists[k] > step * 4.0:
                    break
                dx, dy = v_arr[k]
                norm = math.hypot(dx, dy)
                if norm < 1e-9:
                    break
                x += step * dx / norm
                y += step * dy / norm
                if not self.geom.contains((x, y)):
                    break
                if depression:
                    dy_dep = float(np.interp(x, [p[0] for p in depression], [p[1] for p in depression]))
                    if y > dy_dep:
                        break
                line.append((x, y))
                if x >= xmax - step:
                    break
            if len(line) > 2:
                lines.append(line)
        return lines

    def _elem_velocity_field(self):
        centers, vx, vy, mags = [], [], [], []
        for elem, vel in zip(self.elements, self.velocities):
            pts = self.nodes[elem]
            centers.append((float(np.mean(pts[:, 0])), float(np.mean(pts[:, 1]))))
            vx.append(float(vel[0]))
            vy.append(float(vel[1]))
            mags.append(float(math.hypot(vel[0], vel[1])))
        return centers, vx, vy, mags

    def _compute_discharge(self, xs, heads, bc):
        xmin, _, xmax, _ = self.geom.bounds
        tol = (xs[1] - xs[0]) * 0.6 if len(xs) > 1 else 0.25
        q_left = q_right = q_bottom = q_top = 0.0
        point_discharges = []

        for elem, vel in zip(self.elements, self.velocities):
            pts = self.nodes[elem]
            hx = max(1e-6, abs(pts[1, 0] - pts[0, 0]))
            hy = max(1e-6, abs(pts[3, 1] - pts[0, 1]))
            cx, cy = float(np.mean(pts[:, 0])), float(np.mean(pts[:, 1]))
            h_avg = float(np.mean(heads[elem]))
            kx, kz, _ = self._layer_k(cx, cy)
            vx, vy = float(vel[0]), float(vel[1])
            speed = math.hypot(vx, vy)

            if abs(cx - xmin) <= tol * 1.5:
                q_left += abs(vx) * hy
            if abs(cx - xmax) <= tol * 1.5:
                q_right += abs(vx) * hy
            if abs(cy - self.geom.bounds[1]) <= tol * 1.5:
                q_bottom += vy * hx
            if abs(cy - self.geom.bounds[3]) <= tol * 1.5:
                q_top += vy * hx

            point_discharges.append({
                "x": cx, "y": cy, "H": h_avg,
                "vx": vx, "vy": vy, "v": speed,
                "k_x": kx, "k_z": kz,
            })

        imbalance = q_left - q_right - q_top - abs(q_bottom)
        return {
            "left": q_left,
            "right": q_right,
            "bottom": q_bottom,
            "top": q_top,
            "imbalance": imbalance,
        }, point_discharges

    def solve(self, water_points=None, bc=None, custom_bc=None, drains=None):
        bc = dict(bc or {})
        self.bc_list = [BoundaryCondition.from_dict(d) if isinstance(d, dict) else d for d in (custom_bc or [])]
        raw_drains = drains if drains is not None else self.settings.get("drains", [])
        self.drains = [DrainageZone.from_dict(d) if isinstance(d, dict) else d for d in (raw_drains or [])]

        ppm = float(self.settings.get("points_per_meter", 2.0))
        max_iter = int(self.settings.get("max_iter", 40))
        eps_curve = float(self.settings.get("eps_curve", 0.02))
        dep_iter = bool(self.settings.get("depression_iterations", True))

        xs, ys, active_nodes = self._build_grid(ppm)
        if len(self.elements) == 0:
            return None

        wt = WaterTable(water_points or [])
        _, ymin, _, _ = self.geom.bounds
        left_h = bc.get("left_head")
        self.settings["left_head_abs"] = (ymin + float(left_h)) if left_h is not None else None

        anisotropic = any(abs(l.k_x - l.k_z) > 1e-6 or abs(l.anisotropy_angle) > 1e-6 for l in self.layers.active())
        warnings = []
        if anisotropic:
            warnings.append("Обнаружена анизотропия k_x ≠ k_z: линии тока ортогональны эквипотенциалям строго при k_x = k_z.")

        dep_curve = []
        seep_segs = []
        prev_heads = None
        grad_mags = None
        curve_residual = 0.0
        converged = False
        iters = 0

        n_iters = max_iter if dep_iter else 1
        for it in range(n_iters):
            iters = it + 1
            dep_fn = (
                (lambda x, c=dep_curve: float(np.interp(x, [p[0] for p in c], [p[1] for p in c])))
                if dep_curve
                else (lambda x: wt.y_at(x, default=1e9))
            )
            fixed = self._collect_dirichlet(xs, ys, active_nodes, bc, wt, dep_fn)
            heads, velocities, grad_mags = self._assemble_and_solve(fixed, active_nodes, prev_heads, grad_mags)

            self.head_residual = float(np.max(np.abs(heads - prev_heads))) if prev_heads is not None else 1.0
            new_dep, seep_segs = self._extract_depression(xs, heads, active_nodes, wt)

            if dep_curve and new_dep:
                xs_c = [p[0] for p in dep_curve]
                ys_c = [p[1] for p in dep_curve]
                interp_new = np.interp(xs_c, [p[0] for p in new_dep], [p[1] for p in new_dep])
                curve_residual = float(np.max(np.abs(np.array(ys_c) - interp_new)))
            else:
                curve_residual = 1.0 if it == 0 else 0.0

            dep_curve = new_dep
            prev_heads = heads.copy()

            if dep_iter and it > 0 and curve_residual <= eps_curve and self.head_residual <= eps_curve:
                converged = True
                break
        if not dep_iter:
            converged = True

        self.heads = heads
        self.velocities = velocities

        equipotentials = self._extract_equipotentials(xs, heads, dep_curve, levels=10)
        streamlines = self._trace_streamlines(xs, dep_curve, n_lines=6)
        discharge, point_discharges = self._compute_discharge(xs, heads, bc)

        return FiltrationResult(
            nodes=self.nodes,
            elements=self.elements,
            heads=heads,
            velocities=velocities,
            depression=dep_curve,
            equipotentials=equipotentials,
            streamlines=streamlines,
            seepage_segments=seep_segs,
            discharge=discharge,
            point_discharges=point_discharges,
            iterations=iters,
            curve_residual=curve_residual,
            head_residual=self.head_residual,
            converged=converged,
            warnings=warnings,
            anisotropic=anisotropic,
        )


class FiltrationCalculator:
    def __init__(self, points, layers=None, points_per_meter=2.0, settings=None):
        self.geom = SlopeGeometry(points)
        self.layers = layers if isinstance(layers, LayerCollection) else LayerCollection.from_list(layers or [])
        self.settings = dict(settings or {})
        self.settings.setdefault("points_per_meter", points_per_meter)
        self.error = ""
        self.solver = FEMFiltrationSolver(self.geom, self.layers, settings=self.settings)

    def solve(self, water_points=None, bc=None, custom_bc=None, drains=None):
        self.error = ""
        if not self.geom.valid:
            self.error = "Некорректный контур (нужно минимум 3 точки)."
            return None
        try:
            res = self.solver.solve(water_points=water_points, bc=bc, custom_bc=custom_bc, drains=drains)
            if res is None:
                self.error = "Не удалось построить активные элементы сетки."
            return res
        except Exception as exc:
            self.error = str(exc)
            return None