"""Candidate pool: high-profile X accounts run by INDIVIDUALS.

Only real people are analysed, not companies, brands, outlets, government office accounts, teams,
leagues, bands or aggregators. This list is curated to individuals, and the pipeline enforces it
anyway: X's "business"/"government" labels are excluded outright, and every other account is
classified once by Claude (cached), so a brand that slips in here is still left out.

Every few hours the pipeline looks every candidate up on the X API, drops the ones that did not
post in the last 48 hours, ranks the rest by reach x activity, and keeps the top N (default 100).
Keep the pool larger than N so quiet accounts can drop out.

Handles change. Edit this list freely: unknown or suspended handles are skipped.
"""

CANDIDATES: list[str] = [
    # Tech & business
    "elonmusk", "BillGates", "sundarpichai", "satyanadella", "tim_cook", "JeffBezos",
    "sama", "naval", "pmarca", "paulg", "levelsio", "karpathy", "ylecun", "AndrewYNg",
    "lexfridman", "balajis", "chamath", "DavidSacks", "jason", "garrytan", "VitalikButerin",
    "cz_binance", "saylor", "brian_armstrong", "MKBHD", "mcuban", "jack", "reidhoffman",
    "ID_AA_Carmack", "tobi", "patrickc", "AravSrinivas", "BrianChesky", "Benioff",
    "alexisohanian", "ericschmidt", "tferriss", "KimDotcom",
    # Politics
    "realDonaldTrump", "JDVance", "BarackObama", "JoeBiden", "KamalaHarris", "HillaryClinton",
    "AOC", "BernieSanders", "ewarren", "SenSchumer", "marcorubio", "tedcruz", "RepMTG",
    "GavinNewsom", "RonDeSantis", "VivekGRamaswamy", "RobertKennedyJr", "TulsiGabbard",
    "DonaldJTrumpJr", "nikkihaley", "PeteButtigieg", "narendramodi", "RahulGandhi",
    "ShashiTharoor", "Keir_Starmer", "EmmanuelMacron", "ZelenskyyUa", "JustinTrudeau",
    "netanyahu", "vonderleyen", "JMilei", "NayibBukele", "RishiSunak", "Nigel_Farage",
    # Media & commentary
    "TuckerCarlson", "joerogan", "benshapiro", "billmaher", "piersmorgan", "MeghanMcCain",
    "jordanbpeterson", "SamHarrisOrg", "RealCandaceO", "mtaibbi", "ggreenwald", "bariweiss",
    "MarioNawfal", "FabrizioRomano",
    # Entertainment & sport
    "MrBeast", "KimKardashian", "Cristiano", "neymarjr", "KingJames", "StephenCurry30",
    "rihanna", "katyperry", "taylorswift13", "justinbieber", "ladygaga", "ArianaGrande",
    "Oprah", "MichelleObama", "Jimmyfallon", "TheRock", "ConanOBrien", "SnoopDogg",
    "kanyewest", "drake", "imVkohli", "sachin_rt", "iamsrk", "SrBachchan", "JKRowling",
    "stephenking",
    # Science, finance, misc
    "neiltyson", "Snowden", "CathieDWood", "RayDalio", "billackman", "APompliano",
    "Grimezsz", "hubermanlab", "PeterAttiaMD", "nntaleb", "GretaThunberg",
]


def candidates() -> list[str]:
    """Deduplicated (case-insensitive) candidate handles, original order kept."""
    seen: set[str] = set()
    out: list[str] = []
    for h in CANDIDATES:
        k = h.lower()
        if k not in seen:
            seen.add(k)
            out.append(h)
    return out
