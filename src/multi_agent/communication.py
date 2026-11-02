"""Advisory neighbour messages and a synchronous, timestamped broker.

Messages carry facts measured by the sender at its own lanes; they never
command another agent. A message published at decision epoch t is delivered at
epoch t + interval (one-epoch delay), so no agent's decision depends on a
message computed from another agent's decision at the same epoch.
"""

from collections import Counter
from dataclasses import asdict, dataclass

SCHEMA = "ut04.neighbor_message.v1"


@dataclass(frozen=True)
class NeighborMessage:
    sender: str
    receiver: str
    sim_time_s: int
    # Downstream congestion: the sender's incoming lane that the receiver feeds.
    downstream_lane: str
    downstream_queue: int
    downstream_vehicles: int
    downstream_spillback: bool
    downstream_forecast: float | None
    # Upstream outflow pressure: queued vehicles at the sender whose currently green
    # links feed the receiver's incoming lane, each lane weighted 1/|movements|.
    upstream_lane: str
    outflow_pressure: float
    sender_green_group: str | None
    forecast_valid: bool
    schema: str = SCHEMA

    def as_dict(self):
        return asdict(self)


class CommunicationBroker:
    def __init__(self, neighbors, interval_s):
        self.neighbors = {j: set(n) for j, n in neighbors.items()}
        self.interval_s = interval_s
        self.mailbox = {}            # sim_time_s -> [messages]
        self.stats = Counter()

    def publish(self, messages):
        for m in messages:
            if m.schema != SCHEMA or m.receiver not in self.neighbors.get(m.sender, ()):
                self.stats["rejected"] += 1
                continue
            self.mailbox.setdefault(m.sim_time_s, []).append(m)
            self.stats["published"] += 1

    def deliver(self, receiver, t):
        """Messages to `receiver` from the previous epoch (t - interval); older mail is discarded."""
        for old in [k for k in self.mailbox if k < t - self.interval_s]:
            del self.mailbox[old]
        out = [m for m in self.mailbox.get(t - self.interval_s, []) if m.receiver == receiver]
        self.stats["delivered"] += len(out)
        return out
