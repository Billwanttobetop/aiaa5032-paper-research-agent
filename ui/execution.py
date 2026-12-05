"""Merge nested real call events without losing their start order."""


class Execution:
    def __init__(self):
        self.events = []
        self.seen = set()

    def update(self, trace):
        for event in trace:
            if id(event) not in self.seen:
                self.events.append(event)
                self.seen.add(id(event))
        return self.events
