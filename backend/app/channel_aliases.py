"""Shared TV channel normalization, callsign extraction, and Gracenote alias database.

Used by both rule-based Auto-Match (`m3u_service.py`) and AI Match shortlisting
(`ai_match_service.py`) so IPTV playlist names ("US: Discovery Channel FHD",
"USA | Fox News", "CBS 12 WRDW") reliably resolve to Gracenote callsigns
("DSCHD", "FNCHD", "WRDWDT").
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Set, Tuple

# Noise words stripped when comparing channel display names
NOISE_WORDS_RE = re.compile(
    r"\b("
    r"hd|sd|fhd|uhd|4k|8k|hdtv|dt|tv|hq|lq|raw|hevc|h265|h264|x265|x264|"
    r"1080p|720p|2160p|480p|60fps|50fps|30fps|dolby|atmos|aac|ac3|"
    r"east|west|pacific|eastern|est|edt|pst|pdt|"
    r"us|usa|ca|can|uk|en|eng|english|"
    r"live|backup|bkp|bk|alt|vip|prime|feed|stream|channel|network|television|the"
    r")\b",
    re.IGNORECASE,
)

# Leading country/region/category tags: "|US|", "[USA]", "(US)", "US:", "USA -", "US |", "🇺🇸 US:"
COUNTRY_PREFIX_RE = re.compile(
    r"^\s*(?:[\U0001F1E0-\U0001F1FF]{2}\s*)*"
    r"(?:"
    r"[\[\(\|]\s*(?:US|USA|CA|CAN|UK|EN|ENG|NA|VIP|RAW|4K|UHD|FHD|HD|SD|HEVC)(?:[\s/\-_][A-Z0-9]{1,8})?\s*[\]\)\|]\s*[:\-–|]?\s*|"
    r"(?:US|USA|CA|CAN|UK|EN|ENG|VIP|RAW)\s*[:|\-–/]\s*"
    r")+",
    re.IGNORECASE,
)

# Parenthesized/bracketed quality or region tags like "(HD)", "[FHD]", "(60fps)", "(East)", "(US)"
BRACKET_NOISE_RE = re.compile(
    r"[\(\[]\s*(?:hd|sd|fhd|uhd|4k|8k|hq|lq|raw|hevc|h\.?265|h\.?264|1080p?|720p?|2160p?|"
    r"60fps|50fps|east|west|pacific|eastern|us|usa|ca|can|uk|en|eng|live|backup|bk|bkp|alt|vip|s\d+|feed\s*\d*)\s*[\)\]]",
    re.IGNORECASE,
)

# Gracenote / DirecTV multi-char callsign suffixes (ordered longest first)
CALLSIGN_SUFFIX_RE = re.compile(r"(hdp|hde|hdw|ehd|whd|phd|hd|dt|ld|cd|lp|ca|tv|sd)$", re.IGNORECASE)

# Short stems where a trailing single letter ('h', 'e', 'w', 'p') is a Gracenote HD/East/West flag
SHORT_KNOWN_STEMS: Set[str] = {"fx", "id", "we", "cc", "up", "ci", "e"}

# Generic network/broadcast affiliate words that must NOT be indexed as standalone exact-name targets
# (otherwise any channel mentioning "ABC" or "CBS" blindly matches the first random local affiliate)
GENERIC_AFFILIATE_TOKENS: Set[str] = {
    "abc",
    "cbs",
    "nbc",
    "fox",
    "cw",
    "thecw",
    "pbs",
    "my",
    "mnt",
    "mynetwork",
    "mynetworktv",
    "ind",
    "independent",
    "pay",
    "satellite",
    "local",
    "locals",
    "network",
    "channel",
    "tv",
    "live",
    "news",
    "sports",
    "sport",
    "movie",
    "movies",
    "kids",
    "music",
    "entertainment",
    "family",
    "drama",
    "comedy",
    "hd",
    "sd",
    "east",
    "west",
}

# Common 4-letter English words starting with K or W that are NOT US broadcast callsigns
NON_CALLSIGN_4LETTER: Set[str] = {
    "KIDS", "KING", "KEEP", "KNOW", "KICK", "KILL", "KIND", "KNEE", "KNOT", "KISS", "KITE", "KALE",
    "WEST", "WILD", "WINE", "WORK", "WORD", "WARS", "WEEK", "WELL", "WIDE", "WIFE", "WILL", "WIND",
    "WING", "WIRE", "WISE", "WISH", "WITH", "WOLF", "WOOD", "WOOL", "WARM", "WARN", "WASH", "WAVE",
    "WEAK", "WEAR", "WERE", "WHAT", "WHEN", "WHOM", "WORE", "WORM", "WORN", "WRAP", "WALK", "WALL",
    "WANT", "WARD", "WASP", "WATT", "WEED", "WEEP", "WELD", "WHIP", "WICK", "WINK", "WIPE", "WIRY",
    "WOKS", "WOMB", "WONT", "WREN", "WRIT", "WAVY", "WARY", "WADE", "WAGE", "WAIL", "WAIT", "WAKE",
    "WALE", "WAND", "WANE", "WARE", "WELD", "WENT", "WEPT", "WETS", "WHEY", "WHIR", "WHIT", "WHIZ",
    "WHOA", "WIGS", "WILT", "WIMP", "WINS", "WISP", "WITS", "WOES", "WOKE", "WOKS", "WONS", "WOOS",
    "WOVE", "WUSS",
}

# Standalone 4-letter US/Canada broadcast callsign pattern (e.g. KAKE, WRDW, WCBS, KGTV, WNBC, KSWB)
EMBEDDED_CALLSIGN_RE = re.compile(r"\b([KW][A-Z]{3})(?:-(?:TV|DT|CD|LP|LD|CA))?\b")


# Comprehensive canonical network alias groups:
# Maps canonical_id -> tuple of normalized tokens (all lowercase alphanumeric, no spaces/punctuation)
# covering Gracenote callsigns, common abbreviations, and full IPTV channel names.
CHANNEL_ALIAS_GROUPS: Dict[str, Tuple[str, ...]] = {
    # --- News & Weather ---
    "fox_news": ("fnc", "fnch", "fnchd", "foxnc", "foxnchd", "foxnews", "foxnewschannel", "foxnewshd"),
    "fox_business": ("fbn", "fbnh", "fbnhd", "foxbiz", "foxbusiness", "foxbusinessnetwork"),
    "fox_weather": ("foxwx", "foxweather", "foxweatherhd"),
    "cnn": ("cnn", "cnnh", "cnnhd", "cablenewsnetwork"),
    "cnn_intl": ("cnni", "cnnih", "cnnihd", "cnninternational", "cnnintl"),
    "hln": ("hln", "hlnh", "hlnhd", "headlinenews"),
    "msnbc": ("msnbc", "msnbch", "msnbchd"),
    "cnbc": ("cnbc", "cnbch", "cnbchd"),
    "cnbc_world": ("cnbcw", "cnbcworld"),
    "newsmax": ("newsmax", "newsmx", "nmax", "nmaxhd", "newsmaxtv", "newsmaxhd"),
    "newsnation": ("newsnation", "newstn", "newstnhd", "nwsntn", "nwsntnhd", "wgna", "wgnamerica", "wgnahd"),
    "oann": ("oan", "oann", "oanhd", "oneamericanews", "oneamericanewsnetwork"),
    "cspan": ("cspan", "cspan1", "cspanhd"),
    "cspan2": ("cspan2", "cspan2hd"),
    "cspan3": ("cspan3", "cspan3hd"),
    "weather_channel": ("twc", "twch", "twchd", "weath", "weathhd", "weatherchannel", "theweatherchannel"),
    "accuweather": ("accuw", "accuweath", "accuweather", "accuwx"),
    "bloomberg": ("bloom", "bloomh", "bloomhd", "blmbg", "blmbghd", "bloomberg", "bloombergtv", "bloombergtelevision"),
    "bbc_news": ("bbcwn", "bbcworld", "bbcworldnews", "bbcnews", "bbcnewshd"),
    "bbc_america": ("bbca", "bbcah", "bbcahd", "bbcamerica", "bbcamericahd"),
    "cbs_news": ("cbsn", "cbsnews", "cbsnews247"),
    "nbc_news_now": ("nbcnw", "nbcnewsnow"),
    "abc_news_live": ("abcnl", "abcnewslive"),
    "scripps_news": ("scripps", "scrippsnews", "newsy"),
    "court_tv": ("court", "courttv", "crtv", "courttvhd"),
    "law_crime": ("lawcrime", "lawandcrime", "lawcrimenetwork"),

    # --- Discovery / Lifestyle / Documentary ---
    "discovery": ("dsc", "dsch", "dschd", "disc", "discovery", "discoverychannel"),
    "discovery_life": ("dlf", "dsclf", "dlfhd", "discoverylife"),
    "discovery_family": ("dfam", "dfamhd", "dfchd", "dfc", "discoveryfamily"),
    "investigation_discovery": ("id", "idh", "idhd", "invdisc", "investigationdiscovery"),
    "animal_planet": ("apl", "aplh", "aplhd", "animalplanet", "animalplanethd"),
    "science": ("sci", "scih", "scihd", "science", "sciencechannel"),
    "tlc": ("tlc", "tlch", "tlchd", "thelearningchannel"),
    "travel": ("trav", "travh", "travhd", "trvl", "trvlhd", "travel", "travelchannel"),
    "hgtv": ("hgtv", "hgtvh", "hgtvhd", "homeandgarden", "homegarden"),
    "food_network": ("food", "foodh", "foodhd", "foodnetwork"),
    "cooking": ("cook", "cookh", "cookhd", "cooking", "cookingchannel"),
    "magnolia": ("magn", "magnh", "magnhd", "magnolia", "magnolianetwork", "diy", "diyhd", "diynetwork"),
    "motortrend": ("mtrtrd", "mtrend", "mtrhd", "motortrend", "velocity", "vel", "velhd"),
    "destination_america": ("dam", "damh", "damhd", "dest", "destinationamerica"),
    "ahc": ("ahc", "ahch", "ahchd", "americanheroes", "americanheroeschannel"),
    "own": ("own", "ownh", "ownhd", "oprahwinfrey", "oprahwinfreynetwork"),
    "history": ("hist", "histh", "histhd", "history", "historychannel", "thehistorychannel"),
    "military_history": ("mhist", "milhist", "militaryhistory"),
    "vice": ("vice", "viceh", "vicehd", "viceland", "vicetv"),
    "fyi": ("fyi", "fyih", "fyihd"),
    "ae": ("aetv", "aetvh", "aetvhd", "aande", "aandehd", "ae", "aehd", "artsentertainment"),
    "lifetime": ("life", "lifeh", "lifehd", "lifetime", "lifetimetv"),
    "lmn": ("lmn", "lmnh", "lmnhd", "lifetimemovies", "lifetimemovienetwork"),
    "crime_investigation": ("ci", "cih", "cihd", "crimeandinvestigation", "crimeinvestigation"),
    "natgeo": ("ngc", "ngch", "ngchd", "natgeo", "natgeohd", "nationalgeographic", "nationalgeographicchannel"),
    "natgeo_wild": ("ngw", "ngwh", "ngwhd", "ngwild", "natgeowild", "nationalgeographicwild"),
    "natgeo_mundo": ("ngm", "natgeomundo"),
    "smithsonian": ("smth", "smthhd", "smith", "smithsonian", "smithsonianchannel"),
    "curiosity": ("curio", "curiositystream", "curiosity"),

    # --- General Entertainment / Cable Drama & Comedy ---
    "amc": ("amc", "amch", "amchd"),
    "tnt": ("tnt", "tnth", "tnthd"),
    "tbs": ("tbs", "tbsh", "tbshd"),
    "usa": ("usa", "usah", "usahd", "usanetwork"),
    "syfy": ("syfy", "syfyh", "syfyhd", "scifi", "scifichannel"),
    "trutv": ("trutv", "trutvh", "trutvhd"),
    "bravo": ("brvo", "brvoh", "brvohd", "bravo", "bravohd"),
    "oxygen": ("oxygn", "oxygnhd", "oxy", "oxyhd", "oxygen", "oxygentruecrime"),
    "e_entertainment": ("e", "ehd", "etv", "eentertainment", "eentertainmenttelevision"),
    "fx": ("fx", "fxh", "fxhd"),
    "fxx": ("fxx", "fxxh", "fxxhd"),
    "fxm": ("fxm", "fxmh", "fxmhd", "fxmovie", "fxmoviechannel"),
    "comedy_central": ("cmdy", "cmdyh", "cmdyhd", "comedy", "comedyhd", "comedycentral", "cc", "cchd"),
    "paramount_network": ("par", "parh", "parhd", "parmt", "parmthd", "paramount", "paramountnetwork", "spike"),
    "tv_land": ("tvl", "tvlh", "tvlhd", "tvland", "tvlandhd"),
    "mtv": ("mtv", "mtvh", "mtvhd"),
    "mtv2": ("mtv2", "mtv2h", "mtv2hd"),
    "mtv_classic": ("mtvc", "mtvclassic"),
    "mtv_live": ("mtvl", "mtvlive", "mtvlivehd"),
    "vh1": ("vh1", "vh1h", "vh1hd"),
    "bet": ("bet", "beth", "bethd"),
    "bet_her": ("bether", "bethr", "betherhd"),
    "cmt": ("cmt", "cmth", "cmthd", "countrymusictelevision"),
    "pop": ("pop", "poph", "pophd", "poptv"),
    "logo": ("logo", "logotv", "logohd"),
    "wetv": ("we", "weh", "wehd", "wetv", "wetvhd"),
    "ifc": ("ifc", "ifch", "ifchd", "independentfilmchannel"),
    "sundance": ("sund", "sundh", "sundhd", "sundance", "sundancetv"),
    "tcm": ("tcm", "tcmh", "tcmhd", "turnerclassicmovies", "turnerclassic"),
    "hallmark": ("hall", "hallh", "hallhd", "hallmark", "hallmarkchannel"),
    "hallmark_mystery": ("hmm", "hmmh", "hmmhd", "hallmm", "hallmmhd", "hallmarkmystery", "hallmarkmoviesandmysteries", "hallmarkmoviesmysteries"),
    "hallmark_family": ("hfam", "hfamhd", "hdrama", "halldr", "hallmarkfamily", "hallmarkdrama"),
    "gaf": ("gaf", "gac", "gachd", "gacfm", "gafam", "gafhd", "greatamericanfamily"),
    "uptv": ("up", "uphd", "uptv", "uptvhd"),
    "insp": ("insp", "insph", "insphd", "inspiration"),
    "gsn": ("gsn", "gsnh", "gsnhd", "gameshownetwork"),
    "reelz": ("reelz", "reelzhd", "reelzchannel"),
    "ovation": ("ovatn", "ovatnhd", "ovtn", "ovation", "ovationhd"),
    "axs_tv": ("axs", "axstv", "axstvhd"),
    "rfd_tv": ("rfd", "rfdtv", "rfdtvhd"),
    "freeform": ("free", "freeh", "freehd", "fform", "freeform", "abcfamily"),
    "fuse": ("fuse", "fusehd", "fusetv"),
    "aspire": ("aspr", "aspire", "aspiretv"),
    "cleotv": ("cleo", "cleotv"),
    "tvone": ("tvone", "tvonehd", "tv1"),
    "revolt": ("rvlt", "revolt", "revolttv"),
    "ion": ("ion", "ionh", "ionhd", "iontv", "iontelevision"),
    "ion_mystery": ("ionmys", "ionmystery"),
    "ion_plus": ("ionpls", "ionplus"),

    # --- Kids & Family ---
    "disney": ("disn", "disnh", "disnhd", "disney", "disneychannel"),
    "disney_jr": ("disjr", "dsjr", "disjrhd", "disneyjr", "disneyjunior"),
    "disney_xd": ("dxd", "dxdh", "dxdhd", "disneyxd"),
    "nickelodeon": ("nik", "nikh", "nikhd", "nick", "nickh", "nickhd", "nickelodeon"),
    "nick_jr": ("nkjr", "nickjr", "nickjrhd", "nickjunior"),
    "nicktoons": ("nktn", "nicktn", "nicktoons", "nicktoonshd"),
    "teennick": ("tnick", "teennick"),
    "cartoon_network": ("toon", "toonh", "toonhd", "cn", "cartoonnetwork", "cartoon"),
    "boomerang": ("boom", "boomh", "boomhd", "boomerang"),
    "universal_kids": ("ukids", "universalkids", "sprout"),
    "pbs_kids": ("pbsk", "pbskids"),
    "babyfirst": ("bfirst", "babyfirst", "babyfirsttv"),

    # --- Sports ---
    "espn": ("espn", "espnh", "espnhd"),
    "espn2": ("espn2", "espn2h", "espn2hd"),
    "espnu": ("espnu", "espnuh", "espnuhd"),
    "espnews": ("espnews", "espnnews", "espnewshd", "espnhws"),
    "espn_deportes": ("espnd", "espndeportes"),
    "espn_plus": ("espnplus",),
    "sec_network": ("sec", "secn", "secnhd", "sechd", "secnetwork"),
    "acc_network": ("acc", "accn", "accnhd", "acchd", "accnetwork"),
    "big_ten": ("btn", "btnh", "btnhd", "bigten", "bigtennetwork", "big10", "big10network"),
    "fs1": ("fs1", "fs1h", "fs1hd", "foxsports1"),
    "fs2": ("fs2", "fs2h", "fs2hd", "foxsports2"),
    "fox_deportes": ("foxd", "fdep", "foxdeportes"),
    "fox_soccer_plus": ("fsp", "fsphd", "foxsoccerplus"),
    "cbssn": ("cbssn", "cbssnhd", "cbssports", "cbssportsnetwork"),
    "nfl_network": ("nfl", "nfln", "nflnhd", "nflhd", "nflnet", "nflnetwork"),
    "nfl_redzone": ("nflrz", "redzone", "nflredzone", "rzhd"),
    "mlb_network": ("mlb", "mlbn", "mlbnhd", "mlbhd", "mlbnet", "mlbnetwork"),
    "nba_tv": ("nba", "nbatv", "nbatvh", "nbatvhd", "nbanet", "nbanetwork"),
    "nhl_network": ("nhl", "nhln", "nhlnhd", "nhlhd", "nhlnet", "nhlnetwork"),
    "golf_channel": ("golf", "golfh", "golfhd", "golfchannel"),
    "tennis_channel": ("tenn", "tennh", "tennhd", "tennis", "tennischannel"),
    "outdoor_channel": ("outd", "outdhd", "outdr", "outdoor", "outdoorchannel"),
    "sportsman_channel": ("sprtmn", "sportsman", "sportsmanchannel"),
    "pursuit_channel": ("prst", "pursuit", "pursuitchannel"),
    "mavtv": ("mavtv", "mavtvhd", "mav"),
    "fanduel_tv": ("fdtv", "fdtvhd", "fandueltv", "tvg", "tvghd"),
    "willow": ("wilw", "willow", "willowhd", "willowcricket"),
    "altitude": ("alt", "althd", "altitudesports"),
    "root_sports": ("root", "rootnw", "roothd", "rootsports"),
    "monumental": ("mnmt", "mnmthd", "monumentalsports"),
    "space_city": ("schn", "schnn", "spacecityhomenetwork", "spacecitysports"),
    "chsn": ("chsn", "chsnhd", "chicagosportsnetwork"),
    "bein_sports": ("bein", "beinhd", "beinsports"),
    "tudn": ("tudn", "tudnhd"),
    "yes_network": ("yes", "yeshd", "yesnetwork"),
    "nesn": ("nesn", "nesnhd"),
    "sny": ("sny", "snyhd"),
    "msg": ("msg", "msghd"),
    "msgsn": ("msgsn", "msgsnhd", "msgplus"),
    "masn": ("masn", "masnhd"),
    "masn2": ("masn2", "masn2hd"),
    "marquee": ("marq", "marqhd", "marquee", "marqueesports", "marqueesportsnetwork"),
    "snla": ("snla", "snlahd", "spectrumsportsnetla"),
    "tsn1": ("tsn1", "tsn1hd"),
    "tsn2": ("tsn2", "tsn2hd"),
    "tsn3": ("tsn3", "tsn3hd"),
    "tsn4": ("tsn4", "tsn4hd"),
    "tsn5": ("tsn5", "tsn5hd"),
    "sportsnet_one": ("sn1", "sno", "sportsnetone", "sportsnet1"),
    "sportsnet_360": ("sn360", "sportsnet360"),

    # --- Premium Movies (HBO, Showtime, Starz, Cinemax, MGM+) ---
    "hbo": ("hbo", "hboh", "hbohd", "hboe", "hbow", "hbohde", "hbohdp"),
    "hbo2": ("hbo2", "hbo2h", "hbo2hd", "hbo2e", "hbo2w"),
    "hbo_signature": ("hbosig", "hbos", "hbosighd", "hbosignature"),
    "hbo_family": ("hbofam", "hbof", "hbofamhd", "hbofamily"),
    "hbo_comedy": ("hbocom", "hboc", "hbocomhd", "hbocomedy"),
    "hbo_zone": ("hbozon", "hboz", "hbozonhd", "hbozone"),
    "hbo_latino": ("hbolat", "hbolatino"),
    "cinemax": ("max", "maxh", "maxhd", "cinemax", "maxe", "maxw"),
    "moremax": ("mmax", "mmaxhd", "moremax"),
    "actionmax": ("amax", "amaxhd", "actionmax"),
    "thrillermax": ("tmax", "tmaxhd", "thrillermax"),
    "moviemax": ("mvmax", "moviemax"),
    "5starmax": ("5max", "5starmax", "fivestarmax"),
    "showtime": ("sho", "shoh", "shohd", "show", "showhd", "showtime", "shoe", "showw", "pwithsho", "paramountwithshowtime", "paramountpluswithshowtime"),
    "showtime2": ("sho2", "sho2hd", "show2", "showtime2", "showtimetwo"),
    "showtime_showcase": ("shoc", "shochd", "shoshow", "shoshowcase", "showtimeshowcase"),
    "showtime_extreme": ("shox", "shoxhd", "shoext", "shoextreme", "showtimeextreme"),
    "showtime_next": ("shon", "shonhd", "shonext", "showtimenext"),
    "showtime_women": ("showmn", "showomen", "showtimewomen"),
    "showtime_xbet": ("shoxbet", "shobet", "showtimexbet"),
    "tmc": ("tmc", "tmch", "tmchd", "themoviechannel"),
    "tmc_xtra": ("tmcx", "tmcxhd", "tmcxtra", "themoviechannelxtra"),
    "flix": ("flix", "flixhd"),
    "starz": ("strz", "strzh", "strzhd", "starz", "starzhd", "strze", "strzw"),
    "starz_edge": ("stze", "stzehd", "strzed", "strzedg", "starzedge"),
    "starz_cinema": ("stzcin", "strzci", "strzcin", "starzcinema"),
    "starz_comedy": ("stzcom", "strzco", "strzcom", "starzcomedy"),
    "starz_inblack": ("stzib", "strzib", "starzinblack"),
    "starz_kids": ("stzkf", "strzkf", "starzkids", "starzkidsfamily"),
    "starz_encore": ("encr", "encrh", "encrhd", "stzenc", "encore", "starzencore"),
    "starz_encore_action": ("encra", "stzena", "encoreaction", "starzencoreaction"),
    "starz_encore_classic": ("encrc", "stzencl", "encoreclassic", "starzencoreclassic"),
    "starz_encore_westerns": ("encrw", "stzencw", "encorewesterns", "starzencorewesterns"),
    "starz_encore_black": ("encrb", "stzenb", "encoreblack", "starzencoreblack"),
    "starz_encore_suspense": ("encrs", "stzens", "encoresuspense", "starzencoresuspense"),
    "starz_encore_family": ("encrf", "stzenf", "encorefamily", "starzencorefamily"),
    "mgm_plus": ("mgmp", "mgmphd", "mgmplus", "epix", "epixh", "epixhd"),
    "mgm_plus_hits": ("mgmhits", "mgmplushits", "epix2", "epixhit", "epixhits"),
    "mgm_plus_marquee": ("mgmmarq", "mgmplusmarquee", "epixmarquee"),
    "mgm_plus_drivein": ("mgmdrv", "mgmplusdrivein", "epixdrv", "epixdrivein"),

    # --- OTA Diginets & Spanish & Religious ---
    "metv": ("metv", "metvhd"),
    "metv_toons": ("metvtn", "metvtoons"),
    "metv_plus": ("metvpls", "metvplus"),
    "cozi": ("cozi", "cozitv"),
    "grit": ("grit", "grittv"),
    "laff": ("laff", "lafftv"),
    "bounce": ("bnce", "bounce", "bouncetv"),
    "comet": ("comet", "comettv"),
    "charge": ("charge", "chargetv"),
    "heroes_icons": ("handi", "hni", "heroesandicons", "heroesicons"),
    "antenna_tv": ("anttv", "antennatv"),
    "catchy_comedy": ("catchy", "catchycomedy", "decades"),
    "fetv": ("fetv",),
    "gettv": ("gettv", "get"),
    "start_tv": ("starttv", "start"),
    "story_tv": ("storytv", "storytelevision"),
    "dabl": ("dabl",),
    "rewind_tv": ("rewind", "rewindtv"),
    "tbd": ("tbd", "tbdtv", "roar"),
    "true_crime_network": ("tcn", "truecrime", "truecrimenetwork", "justice"),
    "univision": ("uni", "unihd", "univision"),
    "telemundo": ("tel", "telhd", "telemundo"),
    "unimas": ("unimas", "umashd", "umas"),
    "galavision": ("gala", "galahd", "galavision"),
    "tbn": ("tbn", "tbnhd"),
    "ewtn": ("ewtn", "ewtnhd"),
    "daystar": ("daystar", "dstr"),
    "byutv": ("byu", "byutv", "byutvhd"),
}

# Build reverse lookup maps
ALIAS_TOKEN_TO_CANONICAL: Dict[str, str] = {}
CANONICAL_TO_TOKENS: Dict[str, Tuple[str, ...]] = {}
for _canon_id, _aliases in CHANNEL_ALIAS_GROUPS.items():
    CANONICAL_TO_TOKENS[_canon_id] = _aliases
    for _tok in _aliases:
        ALIAS_TOKEN_TO_CANONICAL.setdefault(_tok, _canon_id)


def clean_channel_name(text: str) -> str:
    """Strip IPTV country/provider prefixes and quality/codec bracket tags while preserving brand identity."""
    s = (text or "").strip()
    if not s:
        return ""
    # Normalize '+' on known brands before stripping punctuation (ESPN+ -> ESPN Plus, MGM+ -> MGM Plus)
    s = re.sub(r"([A-Za-z0-9])\+(?!\w)", r"\1 Plus", s)
    # Normalize A&E -> A and E
    s = re.sub(r"\bA\s*&\s*E\b", "A and E", s, flags=re.IGNORECASE)
    s = COUNTRY_PREFIX_RE.sub("", s)
    # Strip multi-segment category prefixes like "US | SPORTS | ESPN" -> "ESPN"
    if "|" in s:
        parts = [p.strip() for p in s.split("|") if p.strip()]
        if len(parts) >= 2:
            # Drop leading country/genre segments
            while len(parts) > 1 and re.fullmatch(
                r"(?:us|usa|ca|can|uk|en|eng|hd|fhd|uhd|4k|sd|raw|vip|hevc|locals?|sports?|news|movies?|kids|entertainment|usa\s+\w+)",
                parts[0],
                flags=re.IGNORECASE,
            ):
                parts.pop(0)
            s = " ".join(parts)
    s = BRACKET_NOISE_RE.sub(" ", s)
    return re.sub(r"\s+", " ", s).strip(" -:|–—/")


def norm_token(text: str) -> str:
    """Compact alphanumeric token after stripping prefixes and noise words."""
    s = clean_channel_name(text)
    s = NOISE_WORDS_RE.sub(" ", s.lower())
    return re.sub(r"[^a-z0-9]+", "", s)


def callsign_variants(text: str) -> List[str]:
    """Generate clean lookup tokens for channel names and Gracenote callsigns.

    Examples:
    - "ESPNHD" -> ["espnhd", "espn"]
    - "FNCHD" -> ["fnchd", "fnc"]
    - "CNNH" -> ["cnnh", "cnn"]
    - "HBOHDP" -> ["hbohdp", "hbo"]
    - "TBSW" -> ["tbsw", "tbs"]
    - "US: Fox News FHD" -> ["usfoxnewsfhd", "foxnews"]
    """
    cleaned = clean_channel_name(text)
    raw = re.sub(r"[^a-z0-9]+", "", cleaned.lower())
    if not raw:
        return []

    out: List[str] = [raw]

    def _add(tok: str) -> None:
        if tok and len(tok) >= 2 and tok not in out:
            out.append(tok)

    # Iteratively strip Gracenote multi-char suffixes (e.g. HDP, HDE, HD, DT, TV, SD)
    cur = raw
    for _ in range(2):
        stripped = CALLSIGN_SUFFIX_RE.sub("", cur)
        if stripped and stripped != cur and (len(stripped) >= 2 or stripped in SHORT_KNOWN_STEMS):
            _add(stripped)
            cur = stripped
        else:
            break

    # Strip single trailing Gracenote HD/East/West/Pacific flag ('h', 'e', 'w', 'p')
    # ONLY on compact single-word callsigns (<= 8 chars, no spaces in original)
    if " " not in cleaned.strip() and len(cur) >= 3 and cur[-1] in ("h", "e", "w", "p"):
        stem = cur[:-1]
        if len(stem) >= 3 or stem in SHORT_KNOWN_STEMS:
            # Don't turn real words/brands like "show" -> "sho" blindly UNLESS stem is a known alias/callsign,
            # or original was ALL-CAPS callsign like "CNNH", "TBSH", "HBOE", "TBSW", "DSCH", "FNCH"
            if cleaned.strip().isupper() or stem in ALIAS_TOKEN_TO_CANONICAL:
                _add(stem)

    # Also strip noise words and collapse
    nt = norm_token(text)
    _add(nt)
    if nt and len(nt) >= 3:
        nt_s = CALLSIGN_SUFFIX_RE.sub("", nt)
        if nt_s and len(nt_s) >= 2:
            _add(nt_s)

    return out


def extract_embedded_callsigns(text: str) -> List[str]:
    """Extract standalone 4-letter US broadcast callsigns (e.g. 'ABC 10 KAKE Wichita' -> ['KAKE'])."""
    if not text:
        return []
    found: List[str] = []
    for m in EMBEDDED_CALLSIGN_RE.finditer(text.upper()):
        cs = m.group(1)
        if cs in NON_CALLSIGN_4LETTER:
            continue
        if cs not in found:
            found.append(cs)
    return found


def canonical_keys_for_text(text: str) -> List[str]:
    """Resolve a channel name or Gracenote callsign to its canonical alias ID(s)."""
    if not text:
        return []
    keys: List[str] = []
    cleaned = clean_channel_name(text)
    # Try full cleaned name, without leading channel number, and inside parens
    candidates = [cleaned]
    no_num = re.sub(r"^\s*\d+(?:[.\-]\d+)?\s+", "", cleaned).strip()
    if no_num and no_num != cleaned:
        candidates.append(no_num)
    for paren in re.findall(r"[\(\[]([^\)\]]+)[\)\]]", text):
        candidates.append(paren)

    for cand in candidates:
        for tok in callsign_variants(cand):
            cid = ALIAS_TOKEN_TO_CANONICAL.get(tok)
            if cid and cid not in keys:
                keys.append(cid)
    return keys


def significant_words(text: str) -> List[str]:
    """Return meaningful lowercase words (keeping digits like 1, 2, 3) for safe token comparison."""
    s = clean_channel_name(text)
    s = NOISE_WORDS_RE.sub(" ", s.lower())
    words = re.findall(r"[a-z0-9]+", s)
    return [w for w in words if len(w) >= 2 or w.isdigit()]


def detect_feed_preferences(text: str) -> Tuple[bool, bool, bool]:
    """Return (wants_west, wants_east, wants_hd) from channel name / tvg_name / group."""
    s = text or ""
    wants_west = bool(re.search(r"\b(west|pacific|pst|pdt)\b", s, re.IGNORECASE))
    wants_east = bool(re.search(r"\b(east|eastern|est|edt)\b", s, re.IGNORECASE))
    wants_hd = bool(re.search(r"\b(hd|fhd|uhd|4k|1080p?|720p?|hevc)\b", s, re.IGNORECASE))
    return wants_west, wants_east, wants_hd


def is_epg_west_feed(meta: Dict[str, Any]) -> bool:
    cs = (meta.get("call_sign") or "").strip().upper()
    joined = " ".join([cs, *(meta.get("display_names") or [])])
    if re.search(r"\b(west|pacific|pst|pdt)\b", joined, re.IGNORECASE):
        return True
    if len(cs) >= 4 and (cs.endswith(("HDP", "HDW")) or (cs.endswith(("W", "P")) and not cs.endswith("SHOW"))):
        return True
    return False


def is_epg_hd_feed(meta: Dict[str, Any]) -> bool:
    cs = (meta.get("call_sign") or "").strip().upper()
    joined = " ".join([cs, *(meta.get("display_names") or [])])
    if re.search(r"\b(hd|fhd|uhd|4k|hdtv)\b", joined, re.IGNORECASE):
        return True
    if len(cs) >= 4 and cs.endswith(("HD", "HDP", "HDE", "HDW", "EHD", "WHD", "PHD", "DT", "H")):
        return True
    return False


def extract_acronym(text: str) -> str:
    """Build acronym from multi-word channel name (e.g. 'Turner Classic Movies' -> 'tcm', 'Fox Sports 1' -> 'fs1')."""
    cleaned = clean_channel_name(text)
    words = [w for w in re.findall(r"[a-z0-9]+", cleaned.lower()) if w not in ("the", "of", "and", "in", "on", "us", "usa", "hd", "fhd", "uhd", "4k", "sd", "live")]
    if len(words) < 2 or len(words) > 6:
        return ""
    parts = [w if w.isdigit() else w[0] for w in words]
    acr = "".join(parts)
    return acr if len(acr) >= 2 else ""
