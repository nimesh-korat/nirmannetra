"""Version-independent copies of the shipped AI heads.

scikit-learn pickles (joblib) only load in the same scikit-learn version that saved them
(e.g. "'LogisticRegression' object has no attribute 'multi_class'").  The pre-trained heads
that ship inside ml_models/ are therefore stored as plain NumPy arrays (.npz) and evaluated
here with a few lines of NumPy, so they work with any scikit-learn version.
"""
import json

import numpy as np


def _sigmoid(z):
    return 1.0 / (1.0 + np.exp(-np.clip(z, -50, 50)))


class LogReg:
    """Binary logistic regression: p = sigmoid(x·w + b)."""

    def __init__(self, coef, intercept):
        self.coef = np.asarray(coef, np.float64).reshape(-1)
        self.intercept = float(np.asarray(intercept).reshape(-1)[0])

    def predict_proba(self, X):
        p = _sigmoid(np.asarray(X, np.float64) @ self.coef + self.intercept)
        return np.stack([1 - p, p], axis=1)

    @classmethod
    def from_sklearn(cls, m):
        return cls(m.coef_, m.intercept_)

    def arrays(self, prefix):
        return {f"{prefix}__coef": self.coef, f"{prefix}__intercept": np.array([self.intercept])}

    @classmethod
    def from_arrays(cls, z, prefix):
        return cls(z[f"{prefix}__coef"], z[f"{prefix}__intercept"])


class GBTrees:
    """Binary GradientBoostingClassifier: raw = init + lr * Σ tree(x); p = sigmoid(raw)."""

    def __init__(self, init, lr, feature, threshold, left, right, value, offsets):
        self.init, self.lr = float(init), float(lr)
        self.feature, self.threshold = feature.astype(np.int64), threshold.astype(np.float64)
        self.left, self.right = left.astype(np.int64), right.astype(np.int64)
        self.value, self.offsets = value.astype(np.float64), offsets.astype(np.int64)

    def _raw(self, x):
        total = 0.0
        for off in self.offsets:
            n = off
            while self.left[n] != -1:
                n = off + (self.left[n] if x[self.feature[n]] <= self.threshold[n] else self.right[n])
            total += self.value[n]
        return self.init + self.lr * total

    def predict_proba(self, X):
        X = np.asarray(X, np.float64)
        p = np.array([_sigmoid(self._raw(x)) for x in X])
        return np.stack([1 - p, p], axis=1)

    @classmethod
    def from_sklearn(cls, m):
        feats, thr, lft, rgt, val, offs = [], [], [], [], [], []
        off = 0
        for est in m.estimators_[:, 0]:
            t = est.tree_
            offs.append(off)
            feats.append(t.feature); thr.append(t.threshold)
            lft.append(t.children_left); rgt.append(t.children_right)   # kept local to each tree
            val.append(t.value[:, 0, 0])
            off += t.node_count
        cat = np.concatenate
        g = cls(0.0, m.learning_rate, cat(feats), cat(thr), cat(lft), cat(rgt), cat(val), np.array(offs))
        # the prior (init) term differs between versions, so measure it instead of reading it
        x0 = np.zeros((1, m.n_features_in_))
        g.init = float(m.decision_function(x0).reshape(-1)[0]) - g._raw(x0[0])   # g.init is 0 here
        return g

    def arrays(self, prefix):
        return {f"{prefix}__{k}": v for k, v in dict(
            init=np.array([self.init]), lr=np.array([self.lr]), feature=self.feature,
            threshold=self.threshold, left=self.left, right=self.right, value=self.value,
            offsets=self.offsets).items()}

    @classmethod
    def from_arrays(cls, z, prefix):
        g = lambda k: z[f"{prefix}__{k}"]
        return cls(g("init")[0], g("lr")[0], g("feature"), g("threshold"), g("left"),
                   g("right"), g("value"), g("offsets"))


def save(path, models, meta):
    """models: {name: LogReg|GBTrees}; meta: JSON-serialisable dict."""
    arrays = {}
    kinds = {}
    for name, m in models.items():
        arrays.update(m.arrays(name))
        kinds[name] = type(m).__name__
    arrays["__meta__"] = np.frombuffer(json.dumps({"kinds": kinds, **meta}).encode(), np.uint8)
    np.savez_compressed(path, **arrays)


def load(path):
    """Returns a dict: each model by name plus the meta keys."""
    with np.load(path, allow_pickle=False) as z:
        meta = json.loads(bytes(z["__meta__"]).decode())
        out = {}
        for name, kind in meta.pop("kinds").items():
            out[name] = (LogReg if kind == "LogReg" else GBTrees).from_arrays(z, name)
    out.update(meta)
    return out
