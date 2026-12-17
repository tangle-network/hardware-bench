"""A small NSGA-II (Deb, Pratap, Agarwal and Meyarivan 2002) for mixed continuous, integer and choice variables, with
constraint dominance. numpy only: pymoo is not in the toolchain image. Variables are coded on the unit hypercube; the
decode step maps a code to the variable's bounds and floors the integer and choice variables.

usage: search = NSGA2(space, evaluate, seed=0); search.run(pop, generations)
evaluate(codes) -> list of records {"cv": float (0 when feasible), "obj": (floats to minimise) ...}; it is called once per
generation with the offspring's codes, so the caller parallelises it.
"""
from __future__ import annotations

import numpy as np


class Space:
    """specs: list of (lo, hi, kind), kind "f" continuous, "i" integer in [lo, hi], "c" a choice index in [0, hi]."""

    def __init__(self, specs):
        self.lo = np.array([float(s[0]) for s in specs])
        self.hi = np.array([float(s[1]) for s in specs])
        self.kind = [s[2] for s in specs]
        self.n = len(specs)

    def decode(self, u: np.ndarray) -> np.ndarray:
        """A code in [0, 1]^n as variables: continuous ones linearly, each integer or choice uniformly over its values."""
        u = np.clip(u, 0.0, 1.0)
        x = self.lo + u * (self.hi - self.lo)
        for i, k in enumerate(self.kind):
            if k in ("i", "c"):
                span = self.hi[i] - self.lo[i] + 1
                x[i] = self.lo[i] + min(np.floor(u[i] * span), span - 1)
        return x

    def encode(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, float)
        u = (x - self.lo) / np.where(self.hi > self.lo, self.hi - self.lo, 1.0)
        for i, k in enumerate(self.kind):
            if k in ("i", "c"):
                u[i] = (x[i] - self.lo[i] + 0.5) / (self.hi[i] - self.lo[i] + 1)
        return np.clip(u, 0.0, 1.0)


def _sbx(p1, p2, eta, rng, p_cross=0.9):
    c1, c2 = p1.copy(), p2.copy()
    if rng.random() > p_cross:
        return c1, c2
    for i in np.where(rng.random(p1.size) < 0.5)[0]:
        if abs(p1[i] - p2[i]) < 1e-12:
            continue
        u = rng.random()
        beta = (2 * u) ** (1 / (eta + 1)) if u <= 0.5 else (1 / (2 * (1 - u))) ** (1 / (eta + 1))
        c1[i] = 0.5 * ((1 + beta) * p1[i] + (1 - beta) * p2[i])
        c2[i] = 0.5 * ((1 - beta) * p1[i] + (1 + beta) * p2[i])
        if rng.random() < 0.5:
            c1[i], c2[i] = c2[i], c1[i]
    return np.clip(c1, 0, 1), np.clip(c2, 0, 1)


def _polynomial(x, eta, pm, rng):
    for i in np.where(rng.random(x.size) < pm)[0]:
        u = rng.random()
        if u < 0.5:
            x[i] += ((2 * u) ** (1 / (eta + 1)) - 1) * x[i]
        else:
            x[i] += (1 - (2 * (1 - u)) ** (1 / (eta + 1))) * (1 - x[i])
    return np.clip(x, 0, 1)


def _dominates(a, b):
    """Constraint dominance of record a over record b (objectives minimise)."""
    if a["cv"] <= 0 or b["cv"] <= 0:
        if a["cv"] <= 0 and b["cv"] > 0:
            return True
        if a["cv"] > 0 and b["cv"] <= 0:
            return False
        x, y = a["obj"], b["obj"]
        return all(i <= j for i, j in zip(x, y)) and any(i < j for i, j in zip(x, y))
    if a["cv"] != b["cv"]:
        return a["cv"] < b["cv"]
    return False


def non_dominated_sort(recs):
    """Fronts as lists of indices, best first."""
    n = len(recs)
    dominated_by = [[] for _ in range(n)]
    count = [0] * n
    for p in range(n):
        for q in range(p + 1, n):
            if _dominates(recs[p], recs[q]):
                dominated_by[p].append(q)
                count[q] += 1
            elif _dominates(recs[q], recs[p]):
                dominated_by[q].append(p)
                count[p] += 1
    fronts, front = [], [i for i in range(n) if count[i] == 0]
    while front:
        fronts.append(front)
        nxt = []
        for p in front:
            for q in dominated_by[p]:
                count[q] -= 1
                if count[q] == 0:
                    nxt.append(q)
        front = nxt
    return fronts


def crowding(recs, idx, key):
    """Crowding distance of each member of a front, on the coordinates key(record) gives."""
    vals = np.array([key(recs[i]) for i in idx], float)
    n, m = vals.shape
    dist = np.zeros(n)
    if n <= 2:
        return np.full(n, np.inf)
    for j in range(m):
        order = np.argsort(vals[:, j], kind="stable")
        v = vals[order, j]
        span = v[-1] - v[0]
        dist[order[0]] = dist[order[-1]] = np.inf
        if span > 0:
            dist[order[1:-1]] += (v[2:] - v[:-2]) / span
    return dist


class NSGA2:
    def __init__(self, space: Space, evaluate, seed: int = 0, eta_c: float = 20.0, eta_m: float = 20.0):
        self.space, self.evaluate = space, evaluate
        self.rng = np.random.default_rng(seed)
        self.eta_c, self.eta_m = eta_c, eta_m
        self.pm = 1.0 / space.n
        self.pop = None          # codes
        self.recs = None         # records aligned with pop
        self.rank = None
        self.cd = None
        self.n_eval = 0
        self.generation = 0

    def _keys(self, rec):
        # feasible: the objectives; infeasible: the violation then the static objectives, so they still spread out
        return tuple(rec["obj"]) if rec["cv"] <= 0 else (rec["cv"],) + tuple(rec.get("static_obj", ()))

    def _environmental(self, codes, recs, mu):
        fronts = non_dominated_sort(recs)
        rank = np.zeros(len(recs), int)
        cd = np.zeros(len(recs))
        keep = []
        for k, front in enumerate(fronts):
            rank[front] = k
            cd[front] = crowding(recs, front, self._keys)
            if len(keep) + len(front) <= mu:
                keep += front
            else:
                order = sorted(front, key=lambda i: -cd[i])
                keep += order[: mu - len(keep)]
            if len(keep) >= mu:
                break
        keep = sorted(keep)
        return codes[keep], [recs[i] for i in keep], rank[keep], cd[keep]

    def _tournament(self, a, b):
        if self.rank[a] != self.rank[b]:
            return a if self.rank[a] < self.rank[b] else b
        return a if self.cd[a] > self.cd[b] else b

    def state(self) -> dict:
        """Everything the next generation depends on, so a stopped run resumes where it left off."""
        return {"pop": self.pop, "recs": self.recs, "rank": self.rank, "cd": self.cd, "n_eval": self.n_eval,
                "generation": self.generation, "rng": self.rng.bit_generator.state}

    def restore(self, st: dict):
        self.pop, self.recs, self.rank, self.cd = st["pop"], st["recs"], st["rank"], st["cd"]
        self.n_eval, self.generation = st["n_eval"], st["generation"]
        self.rng.bit_generator.state = st["rng"]

    def run(self, pop: int, generations: int, initial=None, on_generation=None, resume: dict | None = None):
        n = self.space.n
        if resume is not None:
            # a checkpoint written after generation g: the population, its ranks and the RNG continue from there
            self.restore(resume)
            start = self.generation + 1
        else:
            codes = self.rng.random((pop, n))
            if initial is not None and len(initial):
                k = min(len(initial), pop)
                codes[:k] = np.asarray(initial[:k])
            recs = self.evaluate(codes)
            self.n_eval += len(recs)
            self.pop, self.recs, self.rank, self.cd = self._environmental(codes, recs, pop)
            if on_generation:
                on_generation(0, self)
            start = 1
        for g in range(start, generations + 1):
            off = []
            idx = np.arange(len(self.pop))
            while len(off) < pop:
                a, b = self.rng.choice(idx, 2, replace=False)
                p1 = self._tournament(a, b)
                a, b = self.rng.choice(idx, 2, replace=False)
                p2 = self._tournament(a, b)
                c1, c2 = _sbx(self.pop[p1], self.pop[p2], self.eta_c, self.rng)
                off += [_polynomial(c1, self.eta_m, self.pm, self.rng), _polynomial(c2, self.eta_m, self.pm, self.rng)]
            off = np.array(off[:pop])
            orecs = self.evaluate(off)
            self.n_eval += len(orecs)
            self.pop, self.recs, self.rank, self.cd = self._environmental(
                np.vstack([self.pop, off]), self.recs + orecs, pop)
            self.generation = g
            if on_generation:
                on_generation(g, self)
        return self.pop, self.recs


def pareto_front(recs):
    """Indices of the feasible records no other feasible record dominates."""
    feas = [i for i, r in enumerate(recs) if r["cv"] <= 0]
    out = []
    for i in feas:
        if not any(_dominates(recs[j], recs[i]) for j in feas if j != i):
            out.append(i)
    return out
