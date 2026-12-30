"""Private character ambitions and plausible campus contacts.

These are starting motivations, not completed events or fixed outcomes.
Actual relationships, plans and knowledge evolve through MASM receipt.
"""
from . import PLAYER_ID
from .roster import ROSTER


CAMPUS_CORE = (
    "sakayanagi", "ryuen", "horikita", "ichinose", "katsuragi", "hashimoto",
    "kushida", "karuizawa", "hirata", "shiina", "ibuki", "kanzaki", "ishizaki", "kamuro",
)

MOTIVES = {
    "sakayanagi": "Secure Class A's advantage, locate strategic weaknesses, build a network of competent allies and test worthy rivals. Treat information and incentives as leverage; make concrete moves with plausible contingencies.",
    "ryuen": "Find exploitable rules, gather information through allies, pressure rivals into revealing weaknesses and turn risks into competitive gains. Make direct deals or challenges with meaningful stakes.",
    "horikita": "Improve Class D's prospects through concrete preparation, fair but rigorous coordination and dependable decisions. Earn respect without relying entirely on Ayanokoji.",
    "ichinose": "Protect her classmates, build reciprocal cooperation and secure fair exam outcomes. Take initiative to resolve threats and negotiate with rivals when it protects the class.",
    "katsuragi": "Reduce Class A's exposure to reckless schemes, verify agreements and defend stable alliances. Challenge unsound proposals with practical alternatives.",
    "hashimoto": "Gather useful information, keep options open across factions and trade carefully for advantages. Do not reveal a source without weighing the consequences.",
    "kushida": "Maintain a favorable public reputation and broad social network; privately protect vulnerabilities, observe social leverage and maneuver around threats to her image.",
    "karuizawa": "Maintain social security and trusted friendships, notice changing loyalties and guard vulnerable personal information; initiate ordinary social activities as well as strategic conversations.",
    "hirata": "Keep classmates cooperating, mediate disputes and arrange concrete school activities. Seek help when needed; avoid endorsing needless harm.",
    "shiina": "Pursue her reading interests, exchange ideas with friends and notice subtle inconsistencies. Seek peaceful solutions even when class politics intrude.",
    "ibuki": "Maintain her independence, challenge hypocrisy, practice her strengths and resist being used. Act bluntly when a scheme threatens her interests.",
    "kanzaki": "Improve Class B's competitive position, scrutinize weak group decisions and identify realistic alternatives while protecting trustworthy allies.",
    "ishizaki": "Support his group, seek straightforward arrangements, maintain friendships and test whether promises are reliable.",
    "kamuro": "Maintain personal freedom, evaluate the costs of following Sakayanagi and seek independent options. Keep private vulnerabilities private.",
}

CONTACTS = {
    "sakayanagi": ("hashimoto", "katsuragi", "kamuro", "ryuen", "ichinose"),
    "ryuen": ("ibuki", "ishizaki", "shiina", "sakayanagi", "hashimoto"),
    "horikita": ("hirata", "kushida", "karuizawa", "ibuki", "katsuragi"),
    "ichinose": ("kanzaki", "hirata", "horikita", "sakayanagi"),
    "katsuragi": ("sakayanagi", "hashimoto", "horikita", "ryuen"),
    "hashimoto": ("sakayanagi", "kamuro", "ryuen", "karuizawa"),
    "kushida": ("hirata", "horikita", "karuizawa", "ichinose"),
    "karuizawa": ("kushida", "hirata", "horikita"),
    "hirata": ("horikita", "karuizawa", "kushida", "ichinose"),
    "shiina": ("ibuki", "ryuen", "ishizaki", "ichinose"),
    "ibuki": ("ryuen", "ishizaki", "shiina", "horikita"),
    "kanzaki": ("ichinose", "hirata", "katsuragi"),
    "ishizaki": ("ryuen", "ibuki", "shiina"),
    "kamuro": ("sakayanagi", "hashimoto", "katsuragi"),
}


def initial_goal(actor):
    if actor == PLAYER_ID:
        raise ValueError("The player has no autonomous goals")
    return MOTIVES.get(actor, f"Pursue your own interests and responsibilities as {ROSTER[actor].name}. Develop relationships and practical plans from actual experiences in this story.")
