import time
from collections import deque

class TimeEstimator:
    def __init__(self, window_sizes=(10, 50, 200)):
        self.window_sizes = window_sizes
        self.windows = [deque(maxlen=size) for size in window_sizes]
        self.time_stamps = deque(maxlen=max(window_sizes))
        self.message_types = {
            'text': deque(maxlen=50),
            'photo': deque(maxlen=30),
            'video': deque(maxlen=20),
            'audio': deque(maxlen=30),
            'document': deque(maxlen=30),
            'sticker': deque(maxlen=50)
        }
        self.last_update = time.time()
        
    def add_message(self, message_type, processing_time):
        now = time.time()
        self.time_stamps.append(now)
        for window in self.windows:
            window.append(processing_time)
        if message_type in self.message_types:
            self.message_types[message_type].append(processing_time)
        self.last_update = now
        
    def get_average_rate(self):
        if not self.time_stamps:
            return 0.0
        rates = []
        for i, window in enumerate(self.windows):
            if len(window) > 1:
                avg_time = sum(window) / len(window)
                rate = 1.0 / avg_time if avg_time > 0 else 0.0
                weight = 1.0 - (i * 0.3)
                rates.append((rate, weight))
        if not rates:
            return 0.0
        weighted_sum = sum(rate * weight for rate, weight in rates)
        total_weight = sum(weight for _, weight in rates)
        return weighted_sum / total_weight if total_weight > 0 else 0.0
        
    def get_average_time_by_type(self, message_type):
        if message_type not in self.message_types or not self.message_types[message_type]:
            return None
        return sum(self.message_types[message_type]) / len(self.message_types[message_type])
        
    def estimate_remaining(self, remaining_messages, message_type_distribution=None):
        rate = self.get_average_rate()
        if rate <= 0:
            return None
        if message_type_distribution and rate > 0:
            estimated_time = 0
            for msg_type, count in message_type_distribution.items():
                avg_time = self.get_average_time_by_type(msg_type)
                if avg_time:
                    estimated_time += count * avg_time
                else:
                    estimated_time += count / rate
            return estimated_time
        else:
            return remaining_messages / rate

def format_hms(seconds):
    seconds = int(max(0, seconds))
    h = seconds // 3600
    m = (seconds % 3600) // 60
    s = seconds % 60
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    else:
        return f"{m:02d}:{s:02d}"
