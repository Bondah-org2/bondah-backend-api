"""
What a Bond Story comment may not contain: phone numbers and other contact
details, sexual language, and insults or curse words.

`check(text)` returns the reason a comment is refused, or None. Text is
normalised first, so the usual disguises (f.u.c.k, fuuuck, sh1t, f**k, full
width or emoji digits, "zero eight zero ...") are read as what they mean.
Latin words match whole words only, so "Sussex", "class" and "cocktail" pass.

To block another word, add it to SEXUAL or ABUSIVE.
"""

import re
import unicodedata

CONTACT = "contact"
SEXUAL_CONTENT = "sexual"
ABUSE = "abusive"

MESSAGES = {
    CONTACT: "Phone numbers, emails and links aren't allowed in comments.",
    SEXUAL_CONTENT: "Sexual language isn't allowed in comments.",
    ABUSE: "Abusive or offensive words aren't allowed in comments.",
}

# ---------------------------------------------------------------- word lists
# Lower case, no accents (ñ is written "ny"). Phrases match across any spacing.

SEXUAL = """
sex sexy sexier sexiest sexual sexually sexting sext sexts sexed seggs secks sexx
porn porno pornos pornography pornographic pornstar pornhub onlyfans xxx nsfw
nude nudes nudity naked horny hornier hornyness horniness bdsm fetish
boob boobs booby boobies tits titties titty nipple nipples penis penises vagina vaginas vaginal
dick dicks cock cocks pussy pussies coochie punani clit clitoris dildo dildos vibrator
orgasm orgasms orgasmic cum cums cumming cumshot semen sperm ejaculate ejaculation
masturbate masturbating masturbation masturbates wank wanking handjob handjobs blowjob blowjobs bj
boner erection deepthroat rimjob anal threesome threesomes 3some foursome gangbang orgy orgies
hookup hookups fwb milf milfs dilf fap fapping creampie doggystyle
konji yansh nyash ngono kutomba tombana kumamake kumamako mkundu mboo obo
sexo sexe sexuel sexuelle sexuales tetas verga polla culo desnuda desnudo desnudas follar
buceta foder foda nichons couilles niquer
""".split()

SEXUAL_PHRASES = [
    "hook up with", "lets hook up", "wanna hook up", "want to hook up", "one night stand",
    "friends with benefits", "sleep with me", "sleep with you", "make love to", "get laid", "got laid",
    "suck my", "suck your", "lick my", "lick your", "bang you", "bang me",
    "send nude", "send nudes", "send pics of your body", "in my bed", "blow job", "hand job", "doggy style",
    "knack you", "knack me", "netflix and chill", "take off your clothes", "take your clothes off",
    "touch yourself", "turn me on", "turns me on", "eat you out", "69 with",
]

ABUSIVE = """
fuck fucks fucked fucker fuckers fucking fuckin fuckboy fuckboys fuk fuks fukin fuking fck fcking fcuk fuq phuck
motherfucker motherfuckers motherfucking mofo wtf stfu gtfo ffs
shit shits shitty shitting shithead shithole bullshit horseshit shite
bitch bitches bitchy bitching biatch bich
ass asses asshole assholes arse arsehole arseholes jackass dumbass dumbasses badass smartass azz azzhole
bastard bastards cunt cunts twat twats wanker wankers prick pricks dickhead dickheads cocksucker cocksuckers
piss pissed pissing pissoff bollocks bugger damn damned dammit goddamn goddamnit crap crappy
slut sluts slutty whore whores hoe hoes thot thots skank skanks prostitute prostitutes
idiot idiots idiotic stupid stupidity stupidly moron morons moronic imbecile imbeciles dumb dumber
retard retards retarded loser losers scumbag scum douche douchebag
nigger niggers nigga niggas faggot faggots fag fags dyke tranny trannies coon kike chink spic paki wetback
rape raped raping rapist rapists kys
mumu olodo ashawo ashewo asewo olosho oloshi werey oponu didirin
kwasia kwasea aboa gyimii shege karuwa
malaya mjinga wajinga pumbavu msenge
puta putas puto putos mierda conyo pendejo pendeja cabron cabrona gilipollas chingar chinga chingada
joder maricon zorra estupido estupida idiota imbecil
caralho porra merda viado vadia arrombado cuzao fdp
putain merde connard connasse salope encule enculer pute putes batard
chutiya chutiye madarchod bhenchod behenchod bhosdike bhosdi gandu gaandu harami
""".split()

ABUSIVE_PHRASES = [
    "shut up", "kill yourself", "kill your self", "go and die", "go die", "i will kill you", "ill kill you",
    "go to hell", "son of a bitch", "piece of shit", "you are ugly", "youre ugly", "you are useless",
    "youre useless", "you are worthless", "youre worthless", "you are a fool", "youre a fool",
    "onye ara", "anu ofia", "dan iska", "omo ale", "durin uwa", "durin uwarka", "wo maame twe",
    "hijo de puta", "filho da puta", "fils de pute", "ta gueule", "vai se foder",
]

# Scripts whose words aren't split by spaces, or whose vowel signs break \b
ANYWHERE = {
    SEXUAL_CONTENT: ["做爱", "性交", "性爱", "色情", "裸照", "约炮", "鸡巴", "सेक्स", "चुदाई", "नंगी", "سكس", "إباحي", "طيز"],
    ABUSE: [
        "操你", "傻逼", "傻屄", "他妈的", "草泥马", "婊子", "贱人", "王八蛋", "混蛋", "白痴", "滚蛋",
        "चूतिया", "मादरचोद", "बहनचोद", "भोसड़ी", "गांडू", "रंडी", "हरामी",
        "شرموط", "قحبة", "عاهرة", "كسمك", "كس أمك", "كس امك", "منيوك", "ابن الكلب", "ابن كلب",
    ],
}

# Read through a space put inside them ("fu ck"); nothing innocent joins to these
SPLIT_WORDS = ["fuck", "fucking", "fucker", "bitch", "bitches", "pussy", "nigga", "nigger", "asshole"]

# Innocent uses of a listed word
ALLOWED = re.compile(r"\bcum laude\b")

# ------------------------------------------------------------- normalisation

LOOKALIKES = str.maketrans("асеорхуіѕкт", "aceopxyiskt")  # Cyrillic to Latin
LEET = str.maketrans("013457@$!|", "oieastasii")


def _normalise(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).lower().replace("ñ", "ny")
    out = []
    for ch in unicodedata.normalize("NFKD", text):
        # Invisible characters, accents, emoji variation marks and key caps
        if unicodedata.category(ch) == "Cf" or "\u0300" <= ch <= "\u036f" or ch in "\ufe0f\u20e3":
            continue
        digit = unicodedata.decimal(ch, None)
        out.append(ch if digit is None else str(digit))
    return "".join(out).translate(LOOKALIKES)


# ------------------------------------------------------------ contact details

LINK = re.compile(
    r"https?://\S+|\bwww\.\S+|\b(?:wa|t)\.me/\S+"
    r"|\b(?:[a-z0-9-]+\.)+(?:com|net|org|info|xyz|io|gg|ng|gh|ke|za)\b(?:/\S*)?"
)
OWN_LINK = re.compile(r"(?:https?://)?(?:www\.)?bondah\.org(?:[/?#]\S*)?[.,!?)]*")
EMAIL = re.compile(
    r"[\w.+-]@[\w-]+\.[a-z]{2,}"
    r"|[\w.+-]\s{0,3}(?:@|\(?\bat\b\)?)\s*[\w-]+\s*(?:\.|\(?\bdot\b\)?)\s*com\b"
    r"|\b(?:gmail|yahoo|hotmail|outlook|icloud)\s*(?:\.|\(?\bdot\b\)?)\s*com\b"
)

DIGIT_WORDS = {
    "zero": "0", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5",
    "six": "6", "seven": "7", "eight": "8", "nine": "9",
    "cero": "0", "uno": "1", "dos": "2", "tres": "3", "cuatro": "4", "cinco": "5",
    "seis": "6", "siete": "7", "ocho": "8", "nueve": "9",
    "un": "1", "deux": "2", "trois": "3", "quatre": "4", "cinq": "5", "sept": "7", "huit": "8", "neuf": "9",
    "um": "1", "dois": "2", "quatro": "4", "sete": "7", "oito": "8", "nove": "9",
}
_WORDS = "|".join(sorted(DIGIT_WORDS, key=len, reverse=True))
DIGIT_WORD = re.compile(rf"(?<![^\W\d_])(?:{_WORDS})(?![^\W\d_])")
REPEATED = re.compile(r"\b(double|triple)\s+(\d)")
# "o8o" or "o l 2": letters standing in for digits next to a real one
LETTER_DIGIT = re.compile(r"(?<![^\W\d_])[oil](?=[\W_]{0,2}\d)|(?<=\d)[oil](?![^\W\d_])")

NOT_PHONES = re.compile(
    r"\b\d{4}[-/.]\d{1,2}[-/.]\d{1,2}\b|\b\d{1,2}[-/.]\d{1,2}[-/.](?:19|20)\d{2}\b"  # dates
    r"|\b\d{1,2}:\d{2}(?::\d{2})?\b"  # times
    r"|\b(?:10/10|100/100)\b"  # scores
)
DIGIT_RUN = re.compile(r"\d(?:[\W_]{0,6}\d){6,}")
YEAR = re.compile(r"(?:19|20)\d{2}")
GROUPED = re.compile(r"[1-9]\d{0,2}(?:[,. ]\d{3})+")


def _is_phone(run: str) -> bool:
    digits = re.sub(r"\D", "", run)
    groups = re.findall(r"\d+", run)
    if all(YEAR.fullmatch(g) for g in groups):
        return False
    # Amounts: 1,234,567 / 250 000 000 / 5000000 / 50000 - 100000
    if GROUPED.fullmatch(run) and (len(digits) == 7 or digits.endswith("000")):
        return False
    if not digits.startswith("0") and all(g.endswith("000") and g.strip("0") for g in groups):
        return False
    return True


def _has_contact(text: str) -> bool:
    if EMAIL.search(text):
        return True
    if any(not OWN_LINK.fullmatch(m.group()) for m in LINK.finditer(text)):
        return True
    text = NOT_PHONES.sub(" x ", text)
    text = DIGIT_WORD.sub(lambda m: DIGIT_WORDS[m.group()], text)
    text = REPEATED.sub(lambda m: m[2] * (2 if m[1] == "double" else 3), text)
    text = LETTER_DIGIT.sub(lambda m: "0" if m.group() == "o" else "1", text)
    return any(_is_phone(m.group()) for m in DIGIT_RUN.finditer(text))


# ---------------------------------------------------------------------- words


def _stretchy(word: str) -> str:
    """Each letter may be repeated (fuuuck); a double letter stays at least double."""
    return "".join(
        f"{re.escape(m[1])}{{{len(m[0])},}}" if len(m[0]) > 1 else f"{re.escape(m[1])}+"
        for m in re.finditer(r"(.)\1*", word)
    )


def _compile(words, phrases):
    words = {w.translate(LEET) for w in words}
    parts = [_stretchy(w) for w in words]
    parts += [r"\W+".join(_stretchy(w.translate(LEET)) for w in p.split()) for p in phrases]
    return re.compile(rf"\b(?:{'|'.join(parts)})\b"), words


_RULES = {
    SEXUAL_CONTENT: _compile(SEXUAL, SEXUAL_PHRASES),
    ABUSE: _compile(ABUSIVE, ABUSIVE_PHRASES),
}
_ANYWHERE = {reason: [_normalise(w) for w in words] for reason, words in ANYWHERE.items()}
_SPLIT = re.compile(rf"\b(?:{'|'.join(_stretchy(w) for w in SPLIT_WORDS)})\b")

TOKEN = re.compile(r"[^\W_]+(?:[@$!|*#]+[^\W_]+)*[$]*|[@$][^\W_]+(?:[@$!|*#]+[^\W_]+)*[$]*")
# "f u c k", "s.e.x": single letters with something between each
SPELLED = re.compile(r"(?<![^\W_])[^\W_](?:[\W_]{1,3}[^\W_](?![^\W_])){2,}")


def _plain(token: str) -> str:
    """Leet spelling read as letters; a plain number stays a number."""
    return token.translate(LEET) if re.search(r"[^\W\d_]", token) else token


def _masked(token: str, words) -> bool:
    """f**k, s*x: every * or # stands for one letter."""
    if sum(ch.isalpha() for ch in token) < 2:
        return False
    pattern = re.compile("".join("[a-z]" if ch in "*#" else re.escape(ch) for ch in token))
    return any(len(w) == len(token) and pattern.fullmatch(w) for w in words)


def _word_reason(text: str):
    text = re.sub(r"['’‘`´]", "", text)
    tokens = [_plain(t) for t in TOKEN.findall(text)]
    plain = ALLOWED.sub(" ", " ".join(tokens))
    spelled = [_plain(re.sub(r"[\W_]+", "", m.group())) for m in SPELLED.finditer(text)]
    masked = [t for t in tokens if "*" in t or "#" in t]

    for reason, (pattern, words) in _RULES.items():
        if pattern.search(plain) or any(w in text for w in _ANYWHERE[reason]):
            return reason
        if any(_masked(t, words) for t in masked):
            return reason
        # "i f u c k you" spells "ifuck": longer words count inside the run
        for run in spelled:
            if pattern.fullmatch(run) or any(len(w) >= 4 and w in run for w in words):
                return reason
    if any(_SPLIT.fullmatch(a + b) for a, b in zip(tokens, tokens[1:])):
        return ABUSE
    return None


def check(text: str):
    """CONTACT, SEXUAL_CONTENT or ABUSE when the comment must be refused, else None."""
    text = _normalise(text or "")
    if _has_contact(text):
        return CONTACT
    return _word_reason(text)
