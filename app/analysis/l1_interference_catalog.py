"""Evidence-aware L1 transfer profiles shared by evaluation, SRS, and pronunciation.

Port of Android ``analysis/L1InterferenceCatalog.kt``.  A profile is a
watchlist, never evidence: the evaluator must first establish an actual error
from the learner transcript before using a profile to explain it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from app.analysis.kotlin_text import trim_indent
from app.analysis.l1_stats import normalize_category


@dataclass(frozen=True)
class L1Pattern:
    id: str
    category: str
    title: str
    transfer_hint: str
    original: str
    corrected: str


@dataclass(frozen=True)
class L1Profile:
    code: str
    name: str
    aliases: frozenset[str]
    pronunciation_focus: str
    patterns: tuple[L1Pattern, ...]


def _p(id: str, category: str, title: str, hint: str,
       original: str, corrected: str) -> L1Pattern:
    return L1Pattern(id, category, title, hint, original, corrected)


def _profile(code: str, name: str, aliases: set[str], pronunciation: str,
             *patterns: L1Pattern) -> L1Profile:
    return L1Profile(code, name, frozenset(aliases), pronunciation, tuple(patterns))


PROFILES: dict[str, L1Profile] = {
    profile.code: profile for profile in (
        _profile(
            "ko", "Korean", {"korean", "한국어", "한국말"},
            "r/l, f/p, voiced/voiceless contrasts, th sounds, final consonants, consonant clusters, inserted vowels, and English word stress",
            _p("ko.articles", "articles", "Missing or wrong articles", "Korean has no article system, so a/an/the may be omitted or selected from discourse context incorrectly.", "I have headache", "I have a headache"),
            _p("ko.plurals", "plurals", "Plural and count marking", "Number can remain implicit in Korean nouns, so English plural -s and count/mass distinctions need checking.", "Take two tablet", "Take two tablets"),
            _p("ko.tense", "verb_tense", "Tense, aspect, and auxiliaries", "Korean tense/aspect and question formation do not map one-to-one to English auxiliary and perfect forms.", "When the pain start?", "When did the pain start?"),
            _p("ko.prepositions", "prepositions", "Particles versus prepositions", "Korean particles cover relations divided among several English prepositions.", "Are you allergic with penicillin?", "Are you allergic to penicillin?"),
            _p("ko.word_order", "word_order", "SOV order and question inversion", "Korean is head-final/SOV and does not use English-style subject-auxiliary inversion.", "You are taking any medication?", "Are you taking any medication?"),
            _p("ko.collocation", "word_choice", "Literal collocation transfer", "A Korean verb-noun pairing may be translated word for word instead of using the English collocation.", "Did you eat the medicine?", "Did you take the medicine?"),
            _p("ko.konglish", "konglish", "Konglish false loans", "Korean English-derived words can have a different form or meaning in international English.", "We will remove the gips", "We will remove the cast"),
            _p("ko.register", "register", "Politeness and clinical softening", "Korean honorific grammar does not map directly to English modal softeners, creating overly blunt or overly formal requests.", "Sit here", "Could you have a seat here?"),
        ),
        _profile(
            "es", "Spanish", {"spanish", "español", "espanol", "castellano"},
            "English vowel reduction and schwa, b/v, y/j, final consonants, initial s-consonant clusters without an added vowel, th contrasts, and stress timing",
            _p("es.articles", "articles", "Article overuse and specificity", "Spanish articles occur in some generic and possessive contexts where English uses no article or a possessive.", "The diabetes is common", "Diabetes is common"),
            _p("es.plurals", "plurals", "Number and mass nouns", "Spanish countability can differ from English, especially with advice, information, and medication names.", "I need some advices", "I need some advice"),
            _p("es.tense", "verb_tense", "Perfect, progressive, and auxiliary choice", "Spanish tense/aspect boundaries and question auxiliaries do not align exactly with English.", "Since when you have the pain?", "How long have you had the pain?"),
            _p("es.prepositions", "prepositions", "Preposition mapping", "High-frequency Spanish prepositions map to several English choices and cannot be translated one-to-one.", "It depends of the result", "It depends on the result"),
            _p("es.word_order", "word_order", "Adjective, subject, and question order", "Spanish permits post-nominal adjectives and more flexible subject placement; English questions require auxiliary inversion.", "You need a treatment different", "You need a different treatment"),
            _p("es.collocation", "word_choice", "Literal collocations", "Common Spanish light verbs and body-state expressions require different English collocations.", "Make a question", "Ask a question"),
            _p("es.false_friends", "word_choice", "False friends", "Cognates may look transparent but differ in meaning, such as constipado and constipated.", "I am constipated with a cold", "I have a cold"),
        ),
        _profile(
            "zh", "Mandarin Chinese", {"chinese", "mandarin", "mandarin chinese", "中文", "普通话", "國語", "国语"},
            "final consonants and clusters, l/n and r/l where audibly relevant, th sounds, tense/lax vowels, plural and past-tense endings, aspiration, and English lexical and sentence stress",
            _p("zh.articles", "articles", "Article selection", "Mandarin has classifiers and demonstratives but no English-equivalent article system.", "Patient has fever", "The patient has a fever"),
            _p("zh.plurals", "plurals", "Plural and count marking", "Nouns generally do not inflect for number in Mandarin, so English plural and count/mass marking may be absent.", "three symptom", "three symptoms"),
            _p("zh.tense", "verb_tense", "Tense versus aspect", "Mandarin relies strongly on aspect markers and context rather than English tense inflection and auxiliaries.", "Yesterday the pain start", "Yesterday the pain started"),
            _p("zh.prepositions", "prepositions", "Coverbs and prepositions", "Mandarin spatial and temporal relations divide differently from English prepositions.", "Discuss about the result", "Discuss the result"),
            _p("zh.word_order", "word_order", "Topic prominence and question order", "Mandarin keeps statement order in many questions and commonly places time/topic material early.", "You take which medicine?", "Which medicine do you take?"),
            _p("zh.copula", "word_choice", "Copula and adjective predicates", "Mandarin adjective predicates do not require an English-style copula, while 是 does not map to every English be context.", "The pain very strong", "The pain is very strong"),
            _p("zh.collocation", "word_choice", "Literal verb-object collocations", "A transparent Mandarin verb-object phrase may need a different conventional English verb.", "Drink the medicine", "Take the medicine"),
        ),
        _profile(
            "ar", "Arabic", {"arabic", "العربية", "عربي"},
            "p/b, v/f where audibly relevant, th contrasts, consonant clusters without inserted vowels, vowel quality and length, final consonants, and English word stress",
            _p("ar.articles", "articles", "Definiteness and article scope", "Arabic definiteness marking differs from English and can encourage the with generic or abstract nouns.", "The blood pressure is important for the health", "Blood pressure is important for health"),
            _p("ar.plurals", "plurals", "Plural agreement and countability", "Arabic plural morphology and agreement patterns differ from regular English plural -s and mass nouns.", "many informations", "a lot of information"),
            _p("ar.tense", "verb_tense", "Tense, aspect, and auxiliary be", "Arabic verbal aspect and English tense/aspect auxiliaries do not correspond one-to-one.", "He was went home", "He went home"),
            _p("ar.prepositions", "prepositions", "Preposition selection", "Arabic prepositions have broader or different ranges than their nearest English equivalents.", "married from", "married to"),
            _p("ar.word_order", "word_order", "VSO/SVO transfer and questions", "Arabic permits verb-initial clauses and forms questions without the same do-support pattern as English.", "What means this result?", "What does this result mean?"),
            _p("ar.copula", "word_choice", "Present copula", "Arabic nominal sentences normally have no overt present-tense copula, which may lead to missing am/is/are.", "The patient stable", "The patient is stable"),
            _p("ar.collocation", "word_choice", "Literal collocation transfer", "Arabic light-verb and causative expressions may be rendered with a non-English collocation.", "Open the oxygen", "Turn on the oxygen"),
        ),
        _profile(
            "hi", "Hindi", {"hindi", "हिन्दी", "हिंदी", "hindustani"},
            "w/v, dental versus alveolar stops, retroflexion when it affects intelligibility, aspiration, th contrasts, consonant clusters, vowel length, and English stress timing",
            _p("hi.articles", "articles", "Article selection", "Hindi has no direct equivalent of English a/an/the, so definiteness may be inferred without an article.", "Patient is in ward", "The patient is in the ward"),
            _p("hi.plurals", "plurals", "Plural and countability", "Hindi number marking and English count/mass boundaries differ, especially for equipment and information.", "many equipment", "a lot of equipment"),
            _p("hi.tense", "verb_tense", "Aspect and auxiliary sequences", "Hindi aspect-plus-auxiliary constructions can transfer into nonstandard English tense or progressive forms.", "I am having pain since Monday", "I have had pain since Monday"),
            _p("hi.prepositions", "prepositions", "Postpositions versus prepositions", "Hindi uses postpositions whose semantic ranges do not map one-to-one onto English prepositions.", "discuss about the scan", "discuss the scan"),
            _p("hi.word_order", "word_order", "SOV order and questions", "Hindi is predominantly SOV and allows question words without English do-support/inversion.", "Which medicine you take?", "Which medicine do you take?"),
            _p("hi.collocation", "word_choice", "Indian-English and literal collocations", "Established local usage or a Hindi light-verb construction may not fit the intended international-English context.", "Give an exam", "Take an exam"),
        ),
        _profile(
            "pt", "Portuguese", {"portuguese", "português", "portugues", "português brasileiro"},
            "English vowel reduction, h, th sounds, r quality only when clarity suffers, final consonants and clusters, -ed endings, consonant voicing, and stress timing",
            _p("pt.articles", "articles", "Article overuse and possessives", "Portuguese uses articles with some generic nouns, names, and possessives where English does not.", "The medicine is important for the health", "Medicine is important for health"),
            _p("pt.plurals", "plurals", "Countability and number", "Portuguese-English countability differs for words such as information, advice, and equipment.", "some informations", "some information"),
            _p("pt.tense", "verb_tense", "Perfect and progressive aspect", "Portuguese perfect/progressive forms cover different time spans from their apparent English counterparts.", "I have this pain since Friday", "I have had this pain since Friday"),
            _p("pt.prepositions", "prepositions", "Preposition mapping", "Portuguese contracted prepositions and verb complements do not translate one-to-one.", "depend of the test", "depend on the test"),
            _p("pt.word_order", "word_order", "Questions and adjective position", "Portuguese can form questions with declarative order and commonly permits adjectives after nouns.", "You take insulin?", "Do you take insulin?"),
            _p("pt.subjects", "word_order", "Null subjects and object pronouns", "Portuguese may omit a recoverable subject and places clitic pronouns differently from English.", "Is important to rest", "It is important to rest"),
            _p("pt.false_friends", "word_choice", "False cognates and collocations", "Close-looking Portuguese and English words can differ in meaning or preferred collocation.", "I pretended to ask about allergies", "I intended to ask about allergies"),
        ),
        _profile(
            "tl", "Tagalog/Filipino", {"tagalog", "filipino", "pilipino", "tagalog/filipino"},
            "f/p and v/b where audibly relevant, th sounds, z/s, tense/lax vowels, final consonant clusters, -ed and plural endings, and English stress placement",
            _p("tl.articles", "articles", "English article selection", "Tagalog ang/ng/sa marking encodes a different set of grammatical and discourse distinctions from a/an/the.", "Patient has the diabetes", "The patient has diabetes"),
            _p("tl.plurals", "plurals", "Plural marking and countability", "Tagalog plural marker mga is separate from the noun, so English noun inflection and mass nouns need explicit attention.", "two medicine", "two medicines"),
            _p("tl.tense", "verb_tense", "Aspect rather than tense", "Tagalog verbs foreground completed, progressive, or contemplated aspect rather than English tense boundaries.", "I take it yesterday", "I took it yesterday"),
            _p("tl.prepositions", "prepositions", "Multi-purpose relation markers", "Tagalog sa and related markers cover meanings divided among English in/on/at/to/for.", "I arrived in Monday", "I arrived on Monday"),
            _p("tl.word_order", "word_order", "Predicate-first order and questions", "Tagalog frequently places predicates before arguments and does not require English do-support.", "What medicine you are taking?", "What medicine are you taking?"),
            _p("tl.pronouns", "word_choice", "Pronoun gender and reference", "Tagalog siya does not distinguish he from she, so English gendered pronouns may be confused.", "She is my father", "He is my father"),
            _p("tl.collocation", "word_choice", "Local or literal collocations", "A Tagalog expression or accepted Philippine-English phrase may need adjustment only when the target audience could misunderstand it.", "Open the light", "Turn on the light"),
        ),
        _profile(
            "ja", "Japanese", {"japanese", "日本語", "にほんご"},
            "r/l, consonant clusters without epenthetic vowels, final consonants, f/h, th sounds, vowel length, mora timing versus English stress timing, and reduced vowels",
            _p("ja.articles", "articles", "Article selection", "Japanese has no article system, so English definiteness and countability must be expressed in a new way.", "I ordered blood test", "I ordered a blood test"),
            _p("ja.plurals", "plurals", "Plural and count marking", "Japanese nouns generally do not inflect obligatorily for number.", "two tablet", "two tablets"),
            _p("ja.tense", "verb_tense", "Tense, aspect, and auxiliaries", "Japanese non-past/past and aspect forms do not map directly to English perfect, progressive, or do-support.", "How long you have this pain?", "How long have you had this pain?"),
            _p("ja.prepositions", "prepositions", "Particles versus prepositions", "Japanese particles encode relations differently from English prepositions and verb complements.", "I explained him the result", "I explained the result to him"),
            _p("ja.word_order", "word_order", "SOV order and omitted arguments", "Japanese is head-final/SOV and routinely omits recoverable subjects and objects.", "This medicine after meals take", "Take this medicine after meals"),
            _p("ja.questions", "word_order", "Question formation", "Japanese question particles do not require English subject-auxiliary inversion or do-support.", "You have allergies?", "Do you have any allergies?"),
            _p("ja.false_friends", "word_choice", "Wasei-eigo false friends", "Japan-made English and shifted loanwords may have another meaning in wider English.", "I live in a mansion", "I live in an apartment building"),
            _p("ja.register", "register", "Honorifics and indirectness", "Japanese honorific and omission strategies can become overly vague or formal in English; patient care needs clear, gentle agency.", "It may be difficult", "I'm afraid we can't do that today"),
        ),
        _profile(
            "id", "Indonesian", {"indonesian", "bahasa indonesia", "bahasa"},
            "th sounds, f/v and z/s where audibly relevant, final consonants and clusters, plural and past-tense endings, tense/lax vowels, schwa, and English word stress",
            _p("id.articles", "articles", "Article selection", "Indonesian has no direct a/an/the system; specificity is expressed through context, demonstratives, or word order.", "Doctor ordered test", "The doctor ordered a test"),
            _p("id.plurals", "plurals", "Plural and count marking", "Indonesian number is often unmarked after numerals and may use reduplication rather than English noun inflection.", "three day", "three days"),
            _p("id.tense", "verb_tense", "Time words versus tense inflection", "Indonesian verbs do not inflect for tense, relying on context and aspect markers.", "Yesterday I feel dizzy", "Yesterday I felt dizzy"),
            _p("id.prepositions", "prepositions", "Preposition mapping", "Indonesian di/ke/dari and English spatial or temporal prepositions divide meanings differently.", "I have worked here since two years", "I have worked here for two years"),
            _p("id.word_order", "word_order", "Questions and noun modifiers", "Indonesian questions need no English do-support, and many modifiers follow the noun.", "You take what medicine?", "What medicine do you take?"),
            _p("id.copula", "word_choice", "Copula omission", "Indonesian nominal and adjectival predicates generally do not require an equivalent of English be.", "The result normal", "The result is normal"),
            _p("id.collocation", "word_choice", "Literal collocations", "Indonesian verb choices and reduplicated expressions may not select the conventional English collocation.", "Drink this medicine", "Take this medicine"),
        ),
        _profile(
            "vi", "Vietnamese", {"vietnamese", "tiếng việt", "tieng viet", "việt ngữ"},
            "final consonants and clusters, final -s and -ed, th sounds, consonant voicing, tense/lax and reduced vowels, consonant clusters without inserted vowels, and English stress and intonation",
            _p("vi.articles", "articles", "Article selection", "Vietnamese classifiers and demonstratives do not form an English-equivalent article system.", "I have headache", "I have a headache"),
            _p("vi.plurals", "plurals", "Plural and count marking", "Vietnamese nouns do not inflect for plural after numerals or quantifiers.", "two week", "two weeks"),
            _p("vi.tense", "verb_tense", "Time/aspect markers versus tense", "Vietnamese verbs do not inflect for English tense; time and aspect are often expressed separately or left to context.", "The pain start yesterday", "The pain started yesterday"),
            _p("vi.prepositions", "prepositions", "Preposition and complement choice", "Vietnamese relational words and English prepositions divide location, time, and verb complements differently.", "I am afraid with needles", "I am afraid of needles"),
            _p("vi.word_order", "word_order", "Questions and noun modification", "Vietnamese wh-words often remain in place, and many modifiers follow nouns.", "You take medicine what?", "What medicine do you take?"),
            _p("vi.copula", "word_choice", "Copula distribution", "Vietnamese là is used with noun predicates but not all adjective predicates, unlike English am/is/are.", "The pain very severe", "The pain is very severe"),
            _p("vi.collocation", "word_choice", "Literal verb-object collocations", "Vietnamese medical and everyday verb-object combinations may require a different English collocation.", "Drink the medicine", "Take the medicine"),
            _p("vi.register", "register", "Kinship address and patient tone", "Vietnamese kinship pronouns encode age and respect; literal transfer can misidentify relationships or sound abrupt in English.", "Grandmother, sit here", "Ma'am, please have a seat here"),
        ),
    )
}


_ALIAS_TO_CODE = {
    alias.lower(): code
    for code, item in PROFILES.items()
    for alias in ({code} | set(item.aliases))
}


def normalize_language_code(native_language: str | None) -> str | None:
    normalized = (native_language or "").strip().lower()
    if not normalized:
        return None
    if normalized in _ALIAS_TO_CODE:
        return _ALIAS_TO_CODE[normalized]
    base = normalized.split("-", 1)[0].split("_", 1)[0]
    return base if base in PROFILES else None


def profile(native_language: str | None) -> L1Profile | None:
    code = normalize_language_code(native_language)
    return PROFILES.get(code) if code else None


def prompt_note(native_language: str | None) -> str:
    item = profile(native_language)
    if item is None:
        return ""
    lines = "\n".join(
        f'- {pattern.id} [{pattern.category}]: {pattern.transfer_hint} '
        f'(observed-form example only: "{pattern.original}" -> "{pattern.corrected}")'
        for pattern in item.patterns
    )
    return trim_indent(f"""
            {item.name.upper()} L1 INTERFERENCE WATCHLIST
            Check these only AFTER transcript evidence establishes a real error. A listed pattern is
            not evidence by itself, and it must not lower a score or create a correction. Learners vary
            by region, proficiency, education, and other languages. When the observed form clearly
            matches a pattern, use its bracketed canonical category, use the listed id as pattern_id,
            and phrase l1_hypothesis as probable rather than certain. A pattern may also be a general
            developmental L2 error, so do not claim L1 causation from one occurrence. Accept legitimate
            regional English varieties unless the form impairs meaning in the stated target context.
            Otherwise set l1_hypothesis=null.
            {lines}
        """)


_ARTICLES = {"a", "an", "the"}
_PREPOSITIONS = {
    "in", "on", "at", "to", "of", "for", "with", "from", "by", "about", "since",
    "during", "after", "before", "into", "over", "under", "between",
}
_EXPLANATION_KEYWORDS = (
    (re.compile(r"\barticle(s)?\b"), "articles"),
    (re.compile(r"\bplural(s)?\b|singular|count noun|uncountable|mass noun"), "plurals"),
    (re.compile(r"\btense\b|past simple|present perfect|aspect\b|subject.?verb agreement"), "verb_tense"),
    (re.compile(r"\bpreposition(s)?\b"), "prepositions"),
    (re.compile(r"word order|inversion|invert|do-support"), "word_order"),
    (re.compile(r"\bregister\b|politeness|too (direct|blunt|formal)|softener"), "register"),
    (re.compile(r"collocation|word choice|false friend|literal translation|natural phrasing|copula"), "word_choice"),
    (re.compile(r"\bkonglish\b|korean loanword"), "konglish"),
)
_KOREAN_LOAN_MARKERS = {
    "gips", "ringer", "hand phone", "handphone", "skinship", "one shot", "burberry",
    "y-shirt", "health club", "eye shopping", "self camera", "selca",
}


def tokens(value: str) -> list[str]:
    return [part for part in re.sub(r"[^a-z\s]", " ", value.lower()).split() if part]


def _remove_each(source: list[str], values: list[str]) -> list[str]:
    result = list(source)
    for value in values:
        if value in result:
            result.remove(value)
    return result


def classify(native_language: str | None, original: str, corrected: str,
             explanation: str, category: str) -> str | None:
    """Refine the edit category; L1 enables only scoped lexical checks."""
    if profile(native_language) is None:
        return None
    canonical = normalize_category(category)
    if canonical is not None and canonical != "other":
        return canonical
    lower_explanation = (explanation or "").lower()
    for regex, candidate in _EXPLANATION_KEYWORDS:
        if regex.search(lower_explanation):
            return candidate
    original_tokens = tokens(original or "")
    corrected_tokens = tokens(corrected or "")
    if not original_tokens or not corrected_tokens:
        return None
    if normalize_language_code(native_language) == "ko":
        lower_original = (original or "").lower()
        if any(marker in lower_original if " " in marker else marker in original_tokens
               for marker in _KOREAN_LOAN_MARKERS):
            return "konglish"
    added = _remove_each(corrected_tokens, original_tokens)
    removed = _remove_each(original_tokens, corrected_tokens)
    if not added and not removed and original_tokens != corrected_tokens:
        return "word_order"
    if any(word in _ARTICLES for word in added + removed):
        return "articles"
    if any(new == old + "s" or new == old + "es" for old in removed for new in added) or any(
        old == new + "s" or old == new + "es" for old in removed for new in added
    ):
        return "plurals"
    if any(word in _PREPOSITIONS for word in added) and any(
        word in _PREPOSITIONS for word in removed
    ):
        return "prepositions"
    return None


def refine_corrections(corrections: list[dict], native_language: str | None) -> list[dict]:
    """Return copies whose categories are consistently refined for every consumer."""
    refined: list[dict] = []
    for correction in corrections or []:
        if not isinstance(correction, dict):
            continue
        item = dict(correction)
        resolved = classify(
            native_language,
            str(item.get("original") or ""),
            str(item.get("corrected") or ""),
            str(item.get("explanation") or ""),
            str(item.get("category") or ""),
        )
        if resolved:
            item["category"] = resolved
        refined.append(item)
    return refined


__all__ = [
    "L1Pattern", "L1Profile", "PROFILES", "normalize_language_code", "profile",
    "prompt_note", "tokens", "classify", "refine_corrections",
]
