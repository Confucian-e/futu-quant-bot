from collections import deque


class MovingAverage:
    def __init__(self):
        self.closes = deque(maxlen=21)

    def update(self, close, position):
        self.closes.append(close)
        prices = list(self.closes)
        if len(prices) < 21:
            return position, "warmup"
        previous = sum(prices[-6:-1]) * 4 - sum(prices[:-1])
        current = sum(prices[-5:]) * 4 - sum(prices[1:])
        if previous <= 0 < current:
            return 1, "cross_up"
        if previous >= 0 > current:
            return 0, "cross_down"
        return position, "hold"
