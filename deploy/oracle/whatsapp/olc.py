"""Open Location Code (plus code) decoder + haversine. Full codes only (e.g. 6JWRCWRV+HR4)."""
import math, re

A = "23456789CFGHJMPQRVWX"
FULL = re.compile(r"^[23456789CFGHJMPQRVWX]{8}\+[23456789CFGHJMPQRVWX]{0,}$|^[23456789CFGHJMPQRVWX]{8,10}\+?[23456789CFGHJMPQRVWX]*$", re.I)


def decode(code):
    """-> (lat, lon) centre of the code's cell. Raises ValueError for short/invalid codes."""
    c = code.strip().upper().replace("+", "")
    if len(c) < 8 or any(ch not in A for ch in c):
        raise ValueError(f"not a full plus code: {code}")
    lat, lon, res = -90.0, -180.0, 20.0
    for i in range(0, min(len(c), 10), 2):
        lat += A.index(c[i]) * res
        lon += A.index(c[i + 1]) * res
        if i + 2 < min(len(c), 10):
            res /= 20
    latres = lonres = res
    for ch in c[10:15]:
        idx = A.index(ch)
        latres /= 5
        lonres /= 4
        lat += (idx // 4) * latres
        lon += (idx % 4) * lonres
    return lat + latres / 2, lon + lonres / 2


def km(a, b):
    """Haversine distance in km between (lat, lon) pairs."""
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    dl = math.radians(b[1] - a[1])
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 12742 * math.asin(math.sqrt(h))
