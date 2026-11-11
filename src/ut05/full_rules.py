"""`full_rules`: every UT-05 rule combined (priority + ped_coop), used as the strongest rule baseline for RL v2.

Order: cooperative scores (UT-04) -> pedestrian terms (w_p, forced switch at X s) -> emergency rule on top.
Supervisor: PedestrianSafetySupervisor (UT-04 checks + EXTEND checks + pedestrian vetoes), so a person on a
crossing outranks an ambulance pre-emption. All parameters are the existing UT05Config defaults.
"""

from multi_agent.policies import CooperativePolicy

from .emergency import PriorityPolicy
from .pedestrians import PedMixin


class FullRulesPolicy(PedMixin, PriorityPolicy):
    name = "full_rules"

    def decide(self, inp, fallback_reason=""):
        base = self.ped_adjust(inp, CooperativePolicy.decide(self, inp, fallback_reason))
        return self.emergency_override(inp, base)
