"""Mesures de fluidité : temps passé dans chaque étape d'un mouvement de souris
et d'une image de la vue. Très léger (un dictionnaire), toujours actif ; le
bouton Diagnostic et le banc `bench.py` en donnent le résumé."""
import time

_stats = {}


def add(name, seconds):
    s = _stats.get(name)
    if s is None:
        _stats[name] = [1, seconds, seconds]
    else:
        s[0] += 1
        s[1] += seconds
        if seconds > s[2]:
            s[2] = seconds


class span:
    """with perf.span("nom"): ..."""

    def __init__(self, name):
        self.name = name

    def __enter__(self):
        self.t0 = time.perf_counter()
        return self

    def __exit__(self, *exc):
        add(self.name, time.perf_counter() - self.t0)
        return False


def reset():
    _stats.clear()


def snapshot():
    """{nom: {"n", "moyenne_ms", "max_ms", "total_ms"}}"""
    return {k: {"n": v[0], "moyenne_ms": 1000.0 * v[1] / v[0], "max_ms": 1000.0 * v[2],
                "total_ms": 1000.0 * v[1]} for k, v in sorted(_stats.items())}


def report():
    lines = []
    for name, s in snapshot().items():
        lines.append("%-22s %6d fois   moyenne %7.2f ms   max %7.2f ms" % (name, s["n"], s["moyenne_ms"],
                                                                         s["max_ms"]))
    return "\n".join(lines) or "aucune mesure"
