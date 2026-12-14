"""Which GunZ chat lines get translated, and how they're cleaned up first.

A VERBATIM port of GemiTok's translate.py (minus its CommentTranslator, whose
job GemiOppa's own translator.py does) — the same detection every fix in that
app was measured against, so the two stay in step. Copy the file over rather
than hand-editing one side; both apps ship as separate distributables, which
is why this is a copy and not a shared import.

Korean is NOT handled here: main.py keeps sending Korean down its own path
(Kiwi spacing, glossary, subject hints). This decides only what to do with
the rest of the chat, translating anything that shows evidence of a language
other than English.
"""

import re
import json
import time
import difflib
import threading
import collections
import unicodedata
import urllib.error
import urllib.request


# HY-MT leaks its control tokens now and then, in several mangled spellings.
_SPECIAL = re.compile(r"<[｜|｠）)]?\s*hy[^>]*>|hy_[Ee]nd_of_sentence", re.I)
_MENTION = re.compile(r"@\S+")
# TikTok's text emote codes ("[smile]", "[wow]") — rendered as images, so they
# must not reach the model, or the subtitle would spell them out.
_EMOTE_CODE = re.compile(r"\[[^\[\]\s]{1,24}\]")
_LETTER = re.compile(r"[^\W\d_]", re.UNICODE)

# A comment older than this when its turn comes is skipped: on a busy stream
# the chat has scrolled past it, and translating it would only delay the
# comments people are actually reading.
_MAX_AGE_S = 12.0
_QUEUE_MAX = 40
_CACHE_MAX = 600


def _norm_words(s):
    """Lowercased words with punctuation and accents stripped, for comparing a
    line with its "translation"."""
    s = unicodedata.normalize("NFKD", s.casefold())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.findall(r"[^\W_]+", s, re.UNICODE)


def is_same_text(src, out):
    """True when the model handed the line back essentially unchanged, i.e.
    it was already English. Tolerates the small edits the model makes to
    English it passes through: capitalisation, punctuation, "vibes"->"vibe"."""
    a, b = _norm_words(src), _norm_words(out)
    if not b:
        return True
    if a == b:
        return True
    return difflib.SequenceMatcher(None, a, b).ratio() >= 0.8


# ----- which comments get a subtitle --------------------------------------
# English must NOT get one; everything else should. Tagalog getting one now
# and then is acceptable (user's call, Sep 21): it beats Spanish going
# untranslated. Recognising English/Tagalog by word lists was tried first and
# failed on real chat (12 of 77 PH comments wrongly subtitled: "sayang",
# "running and gunning", "Niceee") because no list covers a whole language.
#
# So it's the other way round: a comment is only translated when there is
# POSITIVE evidence of another language: a non-Latin script, a letter only
# that language uses, or ONE marker word from the lists below. Anything
# unrecognised (i.e. plain English or plain Tagalog) is left alone.
#
# Marker words are chosen to be common in that language but NOT everyday
# English: with one clue enough, "comment", "gut", "dan", "eu" (EU
# server), "q" (in queue), "est" and "oi" would all subtitle English chat.
# "el" stays despite "El Primo": dropping it missed "gunz el duelo", and an
# English line with a name like that comes back from the model unchanged,
# which is_same_text() already turns into "no subtitle".
# Tagalog borrowed Spanish words ("pero", "siempre", "todo"), which are left
# out too, so all-Tagalog lines mostly stay unsubtitled.
_MARKERS = {
    "es": """que el los las del es eres soy estoy está esta estas estás muy por
             para como cómo porque una unos mucho mucha bien bueno buena hola
             amigo amiga amigos causa pata patas juegas juega jugando jugar
             tienes tengo quiero te mi  nos con sin donde dónde cuando
             cuándo cuanto cuantos cuántos hora todos nada eso ese esa este
             esto aquí aqui ahí saludos buenas noches días pe pues oye habla
             chevere chévere paja bravazo jato xq  puedes puedo vas voy
             hacer hace también tambien mejor hermano gracias jaja jajaja
             jajajaja jeje desde ahora ganas ganar ganaste puede puedes
             conmigo contigo sabes eres mejor peruano peruana lima perú peru
             saludo saludas manda mándame mandame das dame recuerdas
             ayudas enseñas sigues quieres conoces dices ves seguro
             podrás podras puedo entender entiendo entiendes creo verdad
             claro vamos ahorita nunca qué tal sé
             se le  les un en su  al más sobre entre fue sido ser
             estar vez parte tiempo mismo misma cada vida otro otra otros
             otras después despues aunque durante día tanto  ellos tres
             sí dijo menos mundo año años antes algo alguien nadie luego
             entonces así asi allí allá acá tampoco casi solo sólo nomás
             nomas hasta debe deber debes debo poder pueden quiere tiene
             tienen hago haces hizo hecho dice decir digo sabe saber cree
             veo ver juego gana gané perdí perdiste conectas conectar 
             usar compra comprar falta gusta gustan encanta peor poco
             bastante demasiado cosa cosas gente  chico chica pibe
             wey güey weon  parce listo vale  mira igual obvio
             teclado ratón pantalla partida jugador equipo arma  mucho
             ahí pues tienes buenísimo  chido padre neta hablando esperando
             mirando pensando ganando matando llegando trabajando
             estudiando conectando ustedes nosotros nosotras vosotros
             ellas crearon hicieron dijeron fueron""",
    "vi": """chào anh em bạn không được rồi cảm ơn""",
    "pt": """você voce vc não nao obrigado obrigada muito pra tá  meu minha
             isso aqui joga jogo jogar tudo bom olá né também
             kkkk kkkkk kkkkkk noite  tarde valeu irmão parabéns bonito
             lindo saudades beijos abraço brasil sempre vamos
             melhor jogador""",
    "id": """yang ini itu aku kamu gak nggak enggak tidak banget sih dong
             deh kak bagus keren mantap apa kenapa juga sudah udah belum
             terima kasih selamat pagi malam saya anda bisa mau wkwk wkwkwk
             wkwkwkwk semangat kakak abang gimana siapa dimana jangan sekali
             sama-sama indonesia""",
    "fr": """je vous  mais pas très merci bonjour salut avec pour qui quoi
             jeu joue trop oui mdr ptdr bonne bon bonsoir nuit soir matin
             beaucoup bravo bisous coucou frère mec ouf déjà toujours
             vraiment aussi jolie joli heureux anniversaire français
             jouer joues pourquoi ouais""",
    "de": """ich und ist nicht das der sehr danke hallo spiel wie
             auch noch guten morgen abend nacht schön geil krass bruder
             wirklich immer spielen spielst warum wer deutsch deutschland
             grüße tschüss alles klar""",
    "it": """ciao grazie sono molto bene  perché gioco bravo anche questo
             sei buongiorno buonasera notte ragazzi amico bello bella forte
             sempre niente italia italiano giochi giocare adesso""",
    "tr": """merhaba teşekkür teşekkürler nasılsın kardeşim  iyi güzel
             çok evet hayır oyun oynuyorsun selam günaydın türkiye türk""",
}
_MARKERS = {k: set(v.split()) for k, v in _MARKERS.items()}
# Letters that settle the question on their own. (Kept off English/Tagalog
# keyboards entirely, so any of them is strong evidence on its own.)
_LANG_CHARS = {"es": "ñ¿¡áíóú", "pt": "ãõ", "fr": "àèêœù", "de": "äöüß",
               "it": "òì", "tr": "ğşıçö"}
# Vietnamese-only letters (tone-marked vowels and đ/ơ/ư).
_VIETNAMESE = re.compile(r"[ăâđêôơưạảấầẩẫậắằẳẵặẹẻẽếềểễệỉịọỏốồổỗộớờởỡợụủứừửữựỳỵỷỹ]",
                         re.I)
# Scripts that are never English or Tagalog: CJK, kana, Hangul, Thai, Arabic,
# Cyrillic, Devanagari, Hebrew, Greek.
_NON_LATIN = re.compile(
    r"[\u0370-\u03ff\u0400-\u04ff\u0590-\u05ff\u0600-\u06ff\u0900-\u097f"
    r"\u0e00-\u0e7f\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af"
    r"\u1100-\u11ff\u3130-\u318f]")
# Tagalog words. They no longer decide WHETHER a comment is translated (user's
# call, Sep 21), only HOW: a line with more of these than Spanish markers is
# Taglish that happened to contain a Spanish-looking word ("lupet naman te",
# where "te" is "ate"), and gets a Tagalog prompt instead of the Spanish one.
_TAGALOG = set("""
ang ng mga sa ni kay po opo naman lang talaga yung iyong kasi sana nga din
rin daw raw ba pala kaya ito iyan yan yun dito diyan jan doon sino bakit paano
ano hindi di oo wala walang meron mayroon salamat galing ganda gwapo pogi
lodi ko mo niya namin natin nila akin iyo kami tayo sila siya ikaw ako kayo ka
na nang ganun ganyan ganito tapos pag kung kapag kahit lagi agad ulit sige
tara grabe sobra sobrang lakas talo panalo laro maglaro naglaro nag mag kain
tulog ingat mahal kuya ate lods idol pa si uy luh sayang lupet lupit astig
petmalu sana all
""".split())


def looks_tagalog(text):
    words = _words(text)
    tl = sum(1 for w in words if _variants(w) & _TAGALOG)
    es = sum(1 for w in words if _variants(w) & _MARKERS["es"])
    return tl > 0 and tl > es


# "hahaha", "HAHAAHAH", "hahhaha": laughter, neutral. (Spanish "jajaja" and
# Portuguese "kkkk" are NOT neutral: they are markers above.)
_LAUGH = re.compile(r"[haeiou]*h[haeiou]*h[haeiou]*", re.I)


# Spanish infinitive + attached pronoun: entenderme, decirte, verlo,
# ayudarnos. Very Spanish, and not a shape English or Tagalog words take.
_ES_CLITIC = re.compile(r"\w{2,}[aeií]r(me|te|lo|la|los|las|nos|le|les|se)")


# Spanish laughter in any length or spelling: "jajajaj", "jejeje", "jsjsjs".
# ("hahaha" is neutral, see _LAUGH; English/Tagalog chat doesn't laugh in j.)
_ES_LAUGH = re.compile(r"j[aeis]j[aeijs]*")
# Endings English and Tagalog words don't take: realmente, viendo,
# situación. (Not -ando: it matched "commando" and "orlando"; common Spanish
# -ando verbs are in the word list instead.)
# -ieron: plural past tense (vinieron, hicieron). Not -aron: "Aaron".
_ES_SUFFIX = re.compile(r"\w{3,}(ción|ciones|mente|iendo|ieron)")


def _words(text):
    return re.findall(r"[^\W\d_]+", (text or "").casefold())


def _variants(w):
    """The word, plus its de-elongated forms: "niceee" -> "nicee", "nice";
    "sayangggg" -> "sayangg", "sayang"."""
    if not re.search(r"(.)\1\1", w):
        # Ordinary double letters are spelling, not stretching: collapsing
        # them turned English "all" into the Spanish marker "al".
        return {w}
    two = re.sub(r"(.)\1{2,}", r"\1\1", w)
    one = re.sub(r"(.)\1+", r"\1", w)
    return {w, two, one}


def foreign_language(text):
    """Code of the non-English, non-Tagalog language this comment is written
    in, or None when there's no convincing evidence of one."""
    if _NON_LATIN.search(text):
        return "other"
    if _VIETNAMESE.search(text):
        return "vi"
    words = [w for w in _words(text) if not _LAUGH.fullmatch(w)]
    if not words:
        return None
    best, best_n = None, 0
    for lang, markers in _MARKERS.items():
        n = sum(1 for w in words if _variants(w) & markers)
        n += 2 * sum(text.count(c) > 0 for c in _LANG_CHARS.get(lang, ""))
        if lang == "es":
            n += sum(1 for w in words if _ES_CLITIC.fullmatch(w)
                     or _ES_LAUGH.fullmatch(w) or _ES_SUFFIX.fullmatch(w))
        if n > best_n:
            best, best_n = lang, n
    # One clue is enough, and Tagalog words don't veto it. The user's call
    # (Sep 21): a Tagalog comment picking up a subtitle is harmless, a
    # Spanish one going untranslated is not. Requiring two clues, or more
    # clues than Tagalog words, kept missing real Spanish ("pero seguro que
    # podrás entenderme?" had only "que", since "pero" is shared with
    # Tagalog). English is still protected: marker words that are also
    # ordinary English ("comment", "gut", "dan") are kept out of the lists.
    return best


# ----- Peruvian / Latin American chat slang -------------------------------
# The model knows textbook Spanish, not Lima street Spanish. Measured on the
# 1.8B: "habla causa" -> "Speak up", "que paja" -> "what a mess",
# "me voy a mi jato" -> "I'm going to my Jato", "manda saludos pe" ->
# "Hello! Pe." Rewriting the slang into plain Spanish first fixes the meaning
# without asking the model to know it. Whole words, case-insensitive, and
# multi-word phrases first so "habla causa" wins over "causa".
_SLANG = [
    # Game titles, in their official English form. Alone, the model treats
    # "gunz el duelo" as a name and hands back "Gunz Duelo", which the
    # unchanged-output check then throws away.
    ("gunz el duelo", "GunZ: The Duel"),
    ("habla causa", "hola amigo"), ("pa que", "para qué"),("no manches", "increíble"),
    ("manda saludos", "mándame un saludo"), ("me saludas", "me das un saludo"),
    ("causa", "amigo"), ("causita", "amigo"), ("pata", "amigo"),
    ("patas", "amigos"), ("jato", "casa"), ("jatear", "dormir"),
    ("paja", "genial"), ("pajaza", "genial"), ("bacan", "genial"),
    ("bacán", "genial"), ("chévere", "genial"), ("chevere", "genial"),
    ("bravazo", "increíble"), ("bravaza", "increíble"), ("yara", "cuidado"),
    ("chamba", "trabajo"), ("luca", "sol"), ("lucas", "soles"),
    ("jerma", "novia"), ("pe", ""), ("pes", ""),
    ("xq", "por qué"), ("pq", "por qué"), ("porq", "por qué"),
    ("q", "que"), ("tmb", "también"), ("tb", "también"),
    ("toy", "estoy"), ("bn", "bien"), ("grax", "gracias"),
    ("xfa", "por favor"), ("porfa", "por favor"), ("ntp", "no te preocupes"),
]
_SLANG_RE = [(re.compile(r"(?<!\w)" + re.escape(pat) + r"(?!\w)", re.I), rep)
             for pat, rep in _SLANG]


# Clause boundaries: after , . ! ? ; followed by a space (see _translate).
_CLAUSE_SPLIT = re.compile(r"(?<=[,.!?;])\s+")
# A laugh opening the message: "jajaja", "haha", "JAJAJ", "jsjs" (+ comma).
_LEADING_LAUGH = re.compile(r"\s*(j[aeis]j[aeijs]*|h[ae]h[aeh]*|lol|xd+)[\s,!.]+",
                            re.I)
# ...and one closing it: "…? jaja", "… jajaja!!", "… xD".
_TRAILING_LAUGH = re.compile(r"[\s,]+(j[aeis]j[aeijs]*|h[ae]h[aeh]*|lol|xd+)[\s!.]*$",
                             re.I)
# Spanish object/subject pronouns for "me" and "you" (see _translate_clause).
# Only the bare object pronouns, whose owner the model loses track of.
# "conmigo"/"contigo"/"tú" are already unambiguous, and giving them the hint
# broke them: "cásate conmigo" -> "Casement with me!" (3/3) instead of
# "Marry me." (3/3 without).
_ME_TE = re.compile(r"\b(me|te)\b", re.I)
# A request for a shoutout (see _translate), as opposed to "saludos desde".
_SHOUTOUT_REQ = re.compile(
    r"\b(me\s+(das|mandas|envías|envias)\s+un\s+saludo|mándame\s+un\s+saludo"
    r"|mandame\s+un\s+saludo|un\s+saludo\s+(para|a)\b|saludos?\s+(para|a)\b)",
    re.I)
# Phrases that only appear when the model REPLIED to the line as a chatbot
# instead of translating it. Dropping the subtitle beats showing a fake one.
_REPLY = re.compile(
    r"\b(AI assistant|language model|how can I (help|assist)|I('m| am) (an AI|"
    r"here to help)|I don'?t have an? age|here'?s the translation|"
    r"translation:|coming (right )?up)\b", re.I)


_SI_YES = re.compile(
    r"^si(?=[\s,!.]*(?:$|(?:amigo|amiga|bro|claro|obvio|señor|seguro|hermano|"
    r"causa|pa|we|wey|mano|jaja\w*|gracias|por\s+favor)\b))", re.I)


def normalize_slang(text):
    # "jajajaj", "jsjsjs": the model reads a plain "jajaja" as "Haha", but
    # translated odd-length "jajajaj" as "Sure".
    text = re.sub(r"(?<!\w)j[aeis]j[aeijs]*(?!\w)", "jajaja", text, flags=re.I)
    # Chat drops accents, and unaccented "si" is "if", so the model threw the
    # "yes" away: "si amigo!" -> "Hey man!", but "sí amigo!" -> "Sure thing,
    # mate!". Opening a message and followed by a friendly word (or nothing),
    # it's "yes"; "si ganas te sigo" (if you win...) is left alone.
    text = _SI_YES.sub("sí", text)
    for rx, rep in _SLANG_RE:
        text = rx.sub(rep, text)
    return re.sub(r"\s+", " ", text).strip(" ,")


def translatable_text(text):
    """The part of a comment worth sending to the model, or "" when it gets
    no subtitle: English/Tagalog/anything unrecognised (see
    foreign_language), emoji spam, numbers, bare @mentions, emote codes and
    "/reaction" commands never cost a model call."""
    text = _EMOTE_CODE.sub(" ", (text or "")).strip()
    text = re.sub(r"\s+", " ", text)
    if text.startswith("/"):
        return ""
    # @mentions never reach the model: it copies the name into the output and
    # misspells it ("@Rekushin si amigo!" -> "@Rekukshin, my man!"). Twitch
    # also puts the name at the front of every reply. The name is already
    # visible in the original line above the subtitle.
    bare = re.sub(r"\s+", " ", _MENTION.sub(" ", text)).strip(" ,")
    if len(_LETTER.findall(bare)) < 2:
        return ""
    if foreign_language(bare) is None:
        return ""
    return bare
