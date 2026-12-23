class MemoryStorage:
    def __init__(self):
        self.values = {}

    def get(self, key):
        return self.values.get(key)

    def set(self, key, value):
        self.values[key] = value

    def set_text(self, key, value):
        self.values[key] = value.encode("utf-8")

    def get_text(self, key):
        value = self.values.get(key)
        return value.decode("utf-8") if value is not None else None

    def delete(self, key):
        self.values.pop(key, None)
