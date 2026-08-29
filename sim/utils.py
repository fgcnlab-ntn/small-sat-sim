import numpy as np
import numpy.typing as npt
from satvis import visibility_func
import random


def isLOS(a, b, extra_height):
    a = np.array([a / 1000.0]).transpose()
    b = np.array([b / 1000.0]).transpose()
    earth_radius = 6367
    extra_height = extra_height / 1000.0
    vis, phi, a1, a2 = visibility_func.visibilityFunc(a, b, earth_radius, extra_height)
    return vis > 0


def is_line_of_sight(a, b, h=80000, re=6378000):
    def to_array(arr):
        arr = np.array(arr, dtype=float)  # 保證是 ndarray
        if arr.ndim == 1:  # 只有單層時
            arr = arr[None, :]  # 增加一層 → shape (1, N)
        return arr

    a = to_array(a) / 1000.0
    b = to_array(b) / 1000.0
    h = h / 1000.0
    re = re / 1000.0

    d = np.linalg.norm(a - b, axis=1)

    ae = np.sum(a**2, axis=1)
    be = np.sum(b**2, axis=1)
    he = (re + h) ** 2
    d_max = np.sqrt(ae - he) + np.sqrt(be - he)

    return (d <= d_max).astype(int)


def is_line_of_sight_for_gs(g, u, deg=15, re=6378000):
    g = np.array([g / 1000.0])
    u = np.array([u / 1000.0])
    a = u - g

    normal_g = g / np.linalg.norm(g, axis=1)
    normal_a = a / np.linalg.norm(a, axis=1)

    cos = np.sum(normal_g * normal_a, axis=1)
    cos_min = np.cos(np.deg2rad(90 - deg))

    return (cos >= cos_min).astype(int)


def angle(x, y, z) -> float:
    x = np.array(x)
    y = np.array(y)
    z = np.array(z)
    u = y - x
    v = z - x
    cosTheta = np.clip(np.dot(u, v) / (np.linalg.norm(u) * np.linalg.norm(v)), -1.0, 1.0)
    a = np.degrees(np.arccos(cosTheta))

    return a


def vector_cos(u, v) -> float:
    return np.clip(np.dot(u, v) / (np.linalg.norm(u) * np.linalg.norm(v)), -1.0, 1.0)


def vector_angle(u, v) -> float:
    return np.degrees(np.arccos(vector_cos(u, v)))


def rotate(k: npt.NDArray[3], v: npt.NDArray[3], theta) -> npt.NDArray[3]:
    cos = np.cos(theta)
    v_rot = v * cos + np.cross(k, v) * np.sin(theta) + k * np.dot(k, v) * (1 - cos)
    return v_rot


def normalize(v: np.ndarray) -> npt.NDArray[3]:
    if np.linalg.norm(v) == 0:
        return np.array([0.0, 0.0, 0.0])
    v = v / np.linalg.norm(v)
    return v


def rotated_normal(n: npt.NDArray[3], v: npt.NDArray[3], v_n: npt.NDArray[3]) -> npt.NDArray[3]:
    c = np.cross(v, v_n)
    c_norm = np.linalg.norm(c)

    if c_norm < 1e-8:
        return n

    k = c / c_norm
    dot_v = np.dot(v, v_n)
    norm_v = np.linalg.norm(v)
    norm_v_n = np.linalg.norm(v_n)
    cos = np.clip(dot_v / (norm_v * norm_v_n), -1.0, 1.0)
    theta = np.arccos(cos)

    return rotate(k, n, theta)


def rotate_towards(u: np.ndarray, v: np.ndarray, max_deg: float) -> np.ndarray:
    u = u / np.linalg.norm(u)
    v = v / np.linalg.norm(v)

    cos_theta = np.clip(np.dot(u, v), -1.0, 1.0)
    theta = np.degrees(np.arccos(cos_theta))

    if theta <= max_deg:
        return v  # 直接回傳 v（已在可容許角度內）

    # 計算旋轉軸（u × v）
    axis = np.cross(u, v)
    axis_norm = np.linalg.norm(axis)
    if axis_norm < 1e-8:
        # u 和 v 方向一樣或相反，無法定義明確的旋轉軸
        return -u if cos_theta < 0 else u  # 反向或不動

    axis = axis / axis_norm  # 單位化旋轉軸

    # 將 max_deg 轉成弧度
    angle_rad = np.radians(max_deg)

    return rotate(axis, u, angle_rad)


def distance(a, b) -> float:
    return np.sqrt(np.sum(np.power(a - b, 2)))


def great_cycle_distance(a, b) -> float:
    ra = np.sqrt(np.sum(np.power(a, 2)))
    rb = np.sqrt(np.sum(np.power(b, 2)))
    r = (ra + rb) / 2

    d = min(np.sqrt(np.sum(np.power(a - b, 2))), 2 * r)
    return 2 * r * np.arcsin(d / (2 * r))


def random_pairs(N, M):
    all_pairs = [(x, y) for x in range(N - 1) for y in range(x + 1, N)]
    return random.sample(all_pairs, M)
