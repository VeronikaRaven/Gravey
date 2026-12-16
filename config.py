# config.py
"""Константы, нормативы и справочные данные проекта Gravey."""

APP_NAME = "Gravey"
APP_VERSION = "0.3.0" # Версия повышена
PROJECT_FORMAT_VERSION = 2

# --- Нормативы (СП 22.13330.2016, СП 116.13330.2012) ---
SAFETY_FACTORS = {
    "temporary": 1.15,      # Временный
    "permanent": 1.30,      # Постоянный
    "responsible": 1.50     # Ответственный
}
OBJ_TYPE_LABELS = {
    "temporary": "Временный (1.15)",
    "permanent": "Постоянный (1.30)",
    "responsible": "Ответственный (1.50)",
}
WATER_FS_REDUCTION = 0.10
GAMMA_W = 9.81              # кН/м³

# --- Холст и навигация ---
CANVAS_WIDTH = 900
CANVAS_HEIGHT = 600
DEFAULT_SCALE = 20
MIN_SCALE = 1.0
MAX_SCALE = 400.0
GRID_STEP_M = 1.0
ZOOM_FACTOR = 1.1
HISTORY_LIMIT = 20

SCALE_PRESETS = {
    "1:100":  40.0,
    "1:200":  20.0,
    "1:500":  8.0,
    "1:1000": 4.0,
}

COLORS = {
    "bg": "#f0f0f0",
    "canvas_bg": "#ffffff",
    "grid": "#e8e8e8",
    "grid_major": "#d0d0d0",
    "axis": "#000000",
    "slope": "#333333",
    "water": "#1e90ff",       # Ручная вода (голубая)
    "depression": "#00008b",  # Расчетная депрессия (темно-синяя)
    "slip_circle": "#ff0000",
    "slip_other": "#ffb3b3",
    "equipotential": "#9b59b6",
    "streamline": "#00a000",
    "velocity": "#00a000",
    "freeze": "#00bfff",
    "mesh": "#cccccc",
    "layer_line": "#666666",
    "layer_fill": ["#FFB3BA", "#BAFFC9", "#BAE1FF", "#FFFFBA", "#FFDFBA"],
    "drainage": "#800080",    # Цвет дренажа
    "bc_head": "#0066ff",
    "bc_seepage": "#ff8c00",
    "bc_impermeable": "#555555",
    "seepage_zone": "#ff4500",
}

# --- Справочник грунтов ---
SOIL_PRESETS = {
    "Песок": {
        "gamma": 18.0, "c": 1.0, "phi": 30.0, "c_wet": 0.5, "k_c": 0.5, "k_phi": 0.95,
        "k_x": 5.0, "k_z": 3.0, "anisotropy_angle": 0.0, "h_cap": 0.3, 
        "E": 30000.0, "nu": 0.30, "porosity": 0.38, "moisture": 0.18, 
        "rho_dry": 1.65, "rho_sat": 1.95, "c_h_factor": 1.0, "color": "#FFFFBA",
    },
    "Суглинок": {
        "gamma": 19.0, "c": 15.0, "phi": 18.0, "c_wet": 8.0, "k_c": 0.6, "k_phi": 0.80,
        "k_x": 0.05, "k_z": 0.02, "anisotropy_angle": 0.0, "h_cap": 2.0, 
        "E": 15000.0, "nu": 0.35, "porosity": 0.42, "moisture": 0.25, 
        "rho_dry": 1.58, "rho_sat": 1.95, "c_h_factor": 1.2, "color": "#FFB3BA",
    },
    "Глина": {
        "gamma": 20.0, "c": 25.0, "phi": 12.0, "c_wet": 15.0, "k_c": 0.6, "k_phi": 0.80,
        "k_x": 0.001, "k_z": 0.0005, "anisotropy_angle": 0.0, "h_cap": 3.0, 
        "E": 12000.0, "nu": 0.38, "porosity": 0.45, "moisture": 0.30, 
        "rho_dry": 1.55, "rho_sat": 1.98, "c_h_factor": 1.3, "color": "#BAE1FF",
    },
    "Зола (ЗШО)": {
        "gamma": 14.0, "c": 5.0, "phi": 28.0, "c_wet": 2.0, "k_c": 0.4, "k_phi": 0.85,
        "k_x": 0.5, "k_z": 0.15, "anisotropy_angle": 0.0, "h_cap": 1.5, 
        "E": 8000.0, "nu": 0.33, "porosity": 0.50, "moisture": 0.35, 
        "rho_dry": 1.10, "rho_sat": 1.60, "c_h_factor": 1.3, "color": "#BAFFC9",
    },
    "Шлак": {
        "gamma": 16.0, "c": 3.0, "phi": 32.0, "c_wet": 1.5, "k_c": 0.5, "k_phi": 0.90,
        "k_x": 1.5, "k_z": 0.5, "anisotropy_angle": 0.0, "h_cap": 0.5, 
        "E": 12000.0, "nu": 0.30, "porosity": 0.48, "moisture": 0.25, 
        "rho_dry": 1.30, "rho_sat": 1.78, "c_h_factor": 1.2, "color": "#D0D0D0",
    },
}

DEFAULT_SOIL_TYPES = SOIL_PRESETS

def get_soil_by_params(c, phi):
    best_name, best_dist = "Суглинок", float("inf")
    for name, s in SOIL_PRESETS.items():
        d = ((c - s["c"]) / max(s["c"], 1.0)) ** 2 + ((phi - s["phi"]) / 10.0) ** 2
        if d < best_dist:
            best_name, best_dist = name, d
    return best_name

# --- Методы расчёта устойчивости ---
STABILITY_METHODS = {
    "bishop": "Бишоп (упрощённый)",
    "janbu": "Янбу (корректированный)",
    "morgenstern_price": "Моргенштерн-Прайс",
    "fem": "МКЭ (редукция прочности)",
}
# ТЕПЕРЬ ВСЕ МЕТОДОЫ ДОСТУПНЫ
IMPLEMENTED_METHODS = ("bishop", "janbu", "morgenstern_price", "fem")

# --- Граничные условия фильтрации ---
FILTRATION_BC_DEFAULTS = {
    "bottom_impermeable": True,
    "left_head": None,
    "right_head": None,
    "right_seepage": False,
}

BC_TYPES = {
    "impermeable": "Непроницаемая (∂H/∂n = 0)",
    "head":        "Заданный напор H, м от низа",
    "seepage":     "Высачивание (H = z)",
    "water_level": "Уровень воды (H = отметка УГВ)",
}

FILTRATION_SOLVER_SETTINGS = {
    "eps_head": 1e-6,
    "eps_curve": 0.02,
    "max_iter": 40,
    "relax": 0.6,
    "points_per_meter": 2.0,
    "depression_iterations": True,
}

METHOD_INFO_FILTRATION = """МЕТОДИКА РАСЧЁТА ФИЛЬТРАЦИИ
1. Уравнение Лапласа для анизотропной среды решается методом конечных элементов (МКЭ).
2. Граничные условия:
   - Низ: непроницаемый.
   - Боковые грани: заданный напор или высачивание.
   - Верх: атмосферное давление (H=z).
3. Кривая депрессии находится итерационно: на каждом шаге сравнивается 
   геометрическая высота z и расчетный напор H. Если |z-H| > eps, форма кривой корректируется.
4. Результат (кривая депрессии) передается в модуль устойчивости как линия УГВ.
"""

HELP_TEXT = """ГРАВЕЙ — калькулятор устойчивости откосов

1. ГЕОМЕТРИЯ
   Рисуйте контур ЛКМ. ПКМ - удалить точку. Колесо - зум.
   
2. ВОДА И ФИЛЬТРАЦИЯ (Вкладка 2)
   Вода задается ТОЛЬКО снаружи (уровни слева/справа).
   Нажмите "Рассчитать фильтрацию", чтобы получить кривую депрессии внутри.
   
3. УСТОЙЧИВОСТЬ (Вкладка 1)
   Использует расчетную кривую депрессии из вкладки 2 как УГВ.
   Выберите метод (Бишоп, Янбу, М-П, МКЭ) и нажмите "Рассчитать".
   
4. СЛОИ
   Рисуйте слои внутри контура. Двойной клик - свойства.
"""