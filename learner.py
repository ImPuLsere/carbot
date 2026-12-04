"""Учится на 👍/👎 каждого человека отдельно: простая логистическая регрессия без внешних библиотек."""
import math

import db

MIN_LABELS = 15


def features(l, price_s, liq_s, qual_s):
    f = {
        "bias": 1.0,
        "price": price_s / 100,
        "liq": liq_s / 100,
        "qual": qual_s / 100,
        "year": ((l.get("year") or 2015) - 2015) / 10,
        "km": (l.get("mileage") or 150000) / 300000,
        "cheap": 1.0 if (l.get("price") or 0) < 30000 else 0.0,
        "src_olx": 1.0 if l["source"] == "olx" else 0.0,
        f"mm:{l.get('make')}:{l.get('model')}": 1.0,
        f"fuel:{l.get('fuel')}": 1.0,
        f"gb:{l.get('gearbox')}": 1.0,
    }
    return f


class Learner:
    def __init__(self, user):
        self.user = user
        self.w = {}
        self.n = 0
        self.pos = 0

    @property
    def trained(self):
        return self.n >= MIN_LABELS and 0 < self.pos < self.n

    def predict(self, f):
        z = sum(self.w.get(k, 0.0) * v for k, v in f.items())
        return 1 / (1 + math.exp(-max(-30, min(30, z))))

    async def retrain(self):
        data = await db.labeled(self.user)
        self.n, self.pos = len(data), sum(1 for _, y in data if y == 1)
        self.w = {}
        lr, l2 = 0.3, 0.01
        for _ in range(60):
            for f, y in data:
                err = self.predict(f) - y
                for k, v in f.items():
                    self.w[k] = self.w.get(k, 0.0) - lr * (err * v + l2 * self.w.get(k, 0.0))
        return self.n

    def top_likes(self, k=5):
        mm = [(w, key[3:]) for key, w in self.w.items() if key.startswith("mm:")]
        mm.sort(reverse=True)
        return [(name.replace(":", " "), round(w, 2)) for w, name in mm[:k] if w > 0]


_learners: dict[int, Learner] = {}


async def get(user) -> Learner:
    """У каждого человека своя модель вкуса."""
    if user not in _learners:
        _learners[user] = Learner(user)
        await _learners[user].retrain()
    return _learners[user]
