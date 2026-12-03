"""Candidate pool of high-profile X accounts.

Every few hours the pipeline looks every candidate up on the X API, drops the ones that did not
post in the window, ranks the rest by reach x activity, and keeps the top N
(default 100). Keep the pool larger than N so quiet accounts can drop out.

Handles change. Edit this list freely: unknown or suspended handles are skipped.
"""

CANDIDATES: list[str] = [
    # Tech & business
    "elonmusk", "BillGates", "sundarpichai", "satyanadella", "tim_cook", "JeffBezos",
    "sama", "naval", "pmarca", "paulg", "levelsio", "karpathy", "ylecun", "AndrewYNg",
    "lexfridman", "balajis", "chamath", "DavidSacks", "jason", "garrytan", "VitalikButerin",
    "cz_binance", "saylor", "brian_armstrong", "MKBHD", "mcuban", "jack", "reidhoffman",
    "ID_AA_Carmack", "tobi", "patrickc", "AravSrinivas", "OpenAI", "AnthropicAI", "Google",
    "Microsoft", "Apple", "nvidia", "Tesla", "SpaceX", "neuralink", "xai",
    # Politics & government
    "realDonaldTrump", "POTUS", "WhiteHouse", "JDVance", "BarackObama", "JoeBiden",
    "KamalaHarris", "AOC", "BernieSanders", "SenSchumer", "SpeakerJohnson", "marcorubio",
    "GavinNewsom", "RonDeSantis", "narendramodi", "RahulGandhi", "Keir_Starmer",
    "EmmanuelMacron", "ZelenskyyUa", "JustinTrudeau", "netanyahu", "vonderleyen",
    "JMilei", "NayibBukele", "RishiSunak", "Nigel_Farage",
    # Media & commentary
    "TuckerCarlson", "joerogan", "benshapiro", "billmaher", "piersmorgan", "MeghanMcCain",
    "jordanbpeterson", "SamHarrisOrg", "RealCandaceO", "charliekirk11", "mtaibbi",
    "ggreenwald", "bariweiss", "MrBeast", "KimKardashian", "Cristiano", "neymarjr",
    "KingJames", "StephenCurry30", "rihanna", "katyperry", "taylorswift13", "justinbieber",
    "ladygaga", "ArianaGrande", "BTS_twt", "TheEconomist", "nytimes",
    "WSJ", "Reuters", "AP", "BBCBreaking", "CNN", "FoxNews", "business", "FT",
    "washingtonpost", "TIME", "verge", "TechCrunch", "WIRED",
    # Science, finance, misc
    "neiltyson", "NASA", "Snowden", "cathiedwood", "RayDalio",
    "WarrenBuffett", "billackman", "zerohedge", "unusual_whales", "DeItaone",
    "CathieDWood", "APompliano", "Grimezsz", "hubermanlab", "PeterAttiaMD",
    "nntaleb", "GretaThunberg", "JKRowling", "stephenking", "conanobrien",
    "Jimmyfallon", "TheRock", "ConanOBrien", "SnoopDogg", "kanyewest", "drake",
    "ShashiTharoor", "imVkohli", "sachin_rt", "iamsrk", "SrBachchan", "PMOIndia",
    "FabrizioRomano", "ESPN", "NBA", "NFL", "premierleague", "FIFAWorldCup", "F1",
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
