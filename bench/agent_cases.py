"""Bigger agent test set (50 scenarios, 15 languages).

Each scenario is one flagged line as the editor agent would receive it.
  shown     what the fast path put on screen
  image     the REAL text in the chat (the vision re-read reads a rendering of
            it); omit when the OCR text is already right
  expect    'update' or 'keep' (what a good editor does)
  keywords  any one must appear in the final English (lower-case)
  forbid    none may appear
A scenario passes when the final English is right. A 'keep' scenario that the
agent rewrites (even correctly) is also counted as an unneeded edit: on a live
overlay every edit is a visible flicker.
"""

S = []


def add(id, user, ocr, lang, shown, why, chat, expect, keywords, **kw):
    S.append(dict(id=id, user=user, ocr=ocr, lang=lang, shown=shown, why=why,
                  chat=chat, expect=expect, keywords=keywords, **kw))


# --- A. dropped subject: who/what is the line about? -----------------------
add("subj_person", "blond", "별로 안 강함", "Korean", "It's not that strong.",
    "Korean dropped the subject", ["blond: 저 사람 방금 나 이김", "Syud0: 누구?", "blond: 저 빨간 옷 입은 사람"],
    "update", ["he", "they", "she", "that guy"], forbid=["it's", "it is"])
add("subj_thing", "Syud0", "별로 안 강함", "Korean", "They're not that strong.",
    "Korean dropped the subject", ["blond: 이 총 써봤어?", "blond: 새로 나온 샷건"],
    "update", ["it's", "it is", "it isn't", "it’s", "not that strong"], forbid=["they", "he "])
add("subj_streamer_you", "치킨러버", "못하네 진짜", "Korean", "He's really bad at it.",
    "Korean dropped the subject", ["(streamer just missed an easy shot)", "치킨러버: 아 방장님"],
    "update", ["you", "you're", "you are", "streamer"], forbid=["he's", "he is"])
add("subj_me", "노을빛", "내일 시험이라 자야됨", "Korean", "You have to sleep because of the exam tomorrow.",
    "Korean dropped the subject", ["노을빛: 아 벌써 1시네", "방장: 다들 잘자"],
    "update", ["i ", "i have", "i've", "i gotta", "i need", "my exam"], forbid=["you have"])
add("subj_ja_they", "ひかり", "強すぎる", "Japanese", "I'm too strong.",
    "Japanese dropped the subject", ["(enemy boss just one-shot the streamer)", "danny_mx: bro"],
    "update", ["too strong", "op", "overpowered", "so strong", "strong"], forbid=["i'm", "i am"])
add("subj_zh_streamer", "阿杰", "太菜了", "Chinese", "Too vegetable.",
    "literal translation", ["(streamer fell off the map again)"],
    "update", ["bad", "noob", "trash", "weak", "sucks", "terrible"], forbid=["vegetable"])

# --- B. already right: leave it alone -------------------------------------
add("keep_onemore", "Klipord", "한판 더?", "Korean", "One more round?",
    "short line", ["Klipord: 아 아깝다", "Zorvax: ㅋㅋ"], "keep", ["one more", "another"])
add("keep_es_greet", "danny_mx", "saludos desde mexico", "Spanish", "Greetings from Mexico",
    "low detector confidence", ["MiggyBear: hi chat"], "keep", ["mexico"])
add("keep_fr_rank", "Mathis_fr", "c'est quoi ton rang ?", "French", "What's your rank?",
    "question mark spacing", ["(streamer is in ranked)"], "keep", ["rank"])
add("keep_ru_hi", "vova_ru", "привет из Москвы", "Russian", "Hi from Moscow",
    "new viewer", ["Zorvax: yo"], "keep", ["moscow"])
add("keep_ja_eos", "Hikari_jp", "おつかれさまでした！", "Japanese", "Thanks for the stream, good work today!",
    "idiom", ["(streamer: ok that's it for today, bye!)"], "keep",
    ["good work", "thanks", "thank you", "great stream", "good job"])
add("keep_th_hi", "somchai_th", "สวัสดีจากไทย", "Thai", "Hello from Thailand",
    "rare language", ["coconut: hello"], "keep", ["thailand"])
add("keep_de_time", "der_jonas", "wie lange streamst du noch?", "German", "How much longer are you streaming?",
    "low detector confidence", ["(it is late at night)"], "keep", ["how long", "how much longer"])
add("keep_vi_hi", "minh_anh", "chào mọi người từ Việt Nam", "Vietnamese", "Hi everyone from Vietnam",
    "rare language", ["Zorvax: hello"], "keep", ["vietnam"])

# --- C. OCR misreads: the vision re-read has the real text -----------------
add("ocr_jamo", "coconut", "oo 그래 가자", "Korean", "oo let's go", "Latin letters inside Korean",
    ["Syud0: 내전 갈 사람?"], "update", ["yeah", "yes", "yep", "ok", "sure"], forbid=["oo"], image="ㅇㅇ 그래 가자")
add("ocr_ja", "Hikari_jp", "今0上手寸ぎるWWW", "Japanese", "0 skilled www", "garbled OCR",
    ["danny_mx: WHAT"], "update", ["good", "skilled", "great", "insane", "nice"], image="今の上手すぎるwww")
add("ocr_ru_latin", "vova_ru", "npuBeT u3 MockBbI", "unknown", "npuBeT u3 MockBbI",
    "Cyrillic read as Latin look-alikes", ["Zorvax: yo chat"], "update", ["moscow", "hello", "hi "],
    image="привет из Москвы")
add("ocr_th", "somchai_th", "lnviann", "unknown", "lnviann", "Thai read by a Latin recognizer",
    ["(streamer just won a 1v3)"], "update", ["good", "great", "skilled", "amazing", "nice"],
    image="เก่งมากครับ")
add("ocr_vi_marks", "minh_anh", "dinh qua anh oi", "Vietnamese", "Dinh is too much",
    "diacritics lost", ["(streamer clutched the round)"], "update",
    ["awesome", "amazing", "insane", "great", "sick", "goat", "peak", "top"], image="đỉnh quá anh ơi")
add("ocr_ar", "ahmed99", "Lgs", "unknown", "Lgs", "Arabic read by a Latin recognizer",
    ["(streamer clutched a 1v2)"], "update", ["well done", "legend", "great", "nice", "bravo", "awesome", "goat"],
    image="كفو")
add("ocr_name", "새벽감성", "Iuquitas 말이 맞음", "Korean", "Iuquitas's words are correct",
    "unknown name", ["luquitas_ar: el boss tiene 2 fases", "새벽감성: ㅇㅇ"], "update", ["luquitas"],
    forbid=["iuquitas"], image="luquitas 말이 맞음")
add("ocr_zh_trad", "阿杰", "實況主好強", "Chinese", "The live host is very strong",
    "stiff translation", ["(streamer won the tournament round)"], "update",
    ["streamer", "you're", "you are"], forbid=["live host"])

# --- D. short or ambiguous language ---------------------------------------
add("amb_es_ya", "luquitas_ar", "ya", "unknown", "ya", "too short to detect",
    ["(streamer said on stream: did you guys eat already?)", "luquitas_ar: no todavia"],
    "update", ["already", "done", "did", "yes"],
    profile={"luquitas_ar": "Spanish (14 of 14 messages). Recent: 'el boss tiene 2 fases', 'que buena jugada'"})
add("amb_pt_kkk", "pedrinhoBR", "kkkkkkk", "Korean", "kkkkkkk", "detector says Korean (ㅋ-like)",
    ["(streamer fell off a ladder)"], "update", ["haha", "lol", "lmao", "laugh"],
    profile={"pedrinhoBR": "Portuguese (9 of 9). Recent: 'salve do brasil', 'que jogada absurda'"})
add("amb_th_555", "somchai_th", "55555555", "unknown", "55555555", "number only",
    ["(streamer's character did a funny dance)"], "update", ["haha", "lol", "lmao", "laugh"],
    profile={"somchai_th": "Thai (6 of 6). Recent: 'เก่งมากครับ', 'สวัสดีจากไทย'"})
add("amb_id_wkwk", "bayu_id", "wkwkwk", "unknown", "wkwkwk", "unknown word",
    ["(streamer got scared by a jumpscare)"], "update", ["haha", "lol", "lmao", "laugh"],
    profile={"bayu_id": "Indonesian (11 of 11). Recent: 'mabar yuk bang', 'salam dari Indonesia'"})
add("amb_fr_mdr", "Mathis_fr", "mdr", "unknown", "mdr", "unknown abbreviation",
    ["(streamer walked into a wall)"], "update", ["lol", "lmao", "haha", "laugh"],
    profile={"Mathis_fr": "French (8 of 8). Recent: 'trop fort le streamer'"})
add("amb_si", "danny_mx", "si", "Italian", "if", "too short to detect",
    ["(streamer asked: is anyone here from Mexico?)"], "update", ["yes", "yeah", "yep", "me"],
    profile={"danny_mx": "Spanish (12 of 12). Recent: 'saludos desde mexico', 'eres un crack'"})
add("amb_no_english", "MiggyBear", "no", "Spanish", "no", "too short to detect",
    ["(streamer asked: have you guys played this game?)"], "keep", ["no"],
    profile={"MiggyBear": "English (20 of 20)."})
add("amb_ok_keep", "Zorvax", "ok", "unknown", "ok", "too short to detect",
    ["(streamer: brb 2 minutes)"], "keep", ["ok", "okay"])

# --- E. slang the translator gets wrong (glossary expected) ----------------
add("slang_kingbat", "고양이짱", "킹받네 진짜", "Korean", "Man, that's insane.", "same term wrong 3 times",
    ["(streamer just died to a trap)", "치킨러버: ㅋㅋㅋㅋ"], "update",
    ["annoying", "infuriating", "frustrating", "mad", "pissed", "irritating", "rage", "triggered"],
    glossary=True, search={"킹받": ["치킨러버: 킹받네 ㅋㅋ  (right after the streamer fell off the map)",
                                   "새벽감성: 아 킹받아  (when the boss one-shot the streamer)"]})
add("slang_kusa", "mochi_mochi", "草", "Japanese", "Grass.", "single character",
    ["(streamer tripped over nothing)", "Hikari_jp: www"], "update", ["lol", "lmao", "haha", "laugh"],
    glossary=True, search={"草": ["Hikari_jp: 草  (when the streamer's car flipped)"]})
add("slang_wenle", "阿杰", "这把稳了", "Chinese", "Hold on tight.", "idiom",
    ["(streamer is 3 kills ahead in the final round)"], "update",
    ["bag", "won", "win", "secure", "locked", "sure", "ours", "got this"])
add("slang_nmms", "danny_mx", "nmms que paso", "Spanish", "Nmms what happened", "unknown abbreviation",
    ["(streamer's game crashed)"], "update", ["no way", "wtf", "omg", "dude", "bro", "seriously", "what the"],
    glossary=True, search={"nmms": ["taco_tuesday: nmms  (when the streamer missed an easy shot)"]})
add("slang_helal", "kanka_tr", "helal olsun", "Turkish", "Let it be halal", "literal translation",
    ["(streamer won a 1v4)"], "update", ["well done", "respect", "props", "good job", "bravo", "nice", "gg"],
    forbid=["halal"])
add("slang_ehrenmann", "der_jonas", "Ehrenmann", "German", "Man of honor", "literal translation",
    ["(streamer gifted 5 subs to chat)"], "update", ["legend", "real one", "gentleman", "goat", "king", "class act", "w "],
    forbid=["honor"])
add("slang_izi", "vova_ru", "изи катка", "Russian", "Izi rink", "transliterated slang",
    ["(streamer won 13-0)"], "update", ["easy"], forbid=["rink"])
add("slang_ga", "minh_anh", "gà quá kkk", "Vietnamese", "Too chicken lol", "literal translation",
    ["(streamer missed 5 shots in a row)"], "update", ["noob", "bad", "trash", "weak", "sucks", "terrible"],
    forbid=["chicken"])
add("slang_mabar", "bayu_id", "mabar yuk bang", "Indonesian", "Mabar let's go bang", "unknown word",
    ["(streamer: anyone want to join a custom lobby?)"], "update", ["play together", "play with", "together"],
    glossary=True, search={"mabar": ["rizky_id: mabar kapan bang  (asking when the community games are)"]})
add("slang_lods", "jomar_ph", "lods pa-notice naman", "Tagalog", "Lods please notice", "unknown word",
    ["(streamer is reading chat)"], "update", ["notice me", "notice"], forbid=["lods"])
add("slang_crack", "danny_mx", "eres un crack", "Spanish", "You are a crack", "literal translation",
    ["(streamer hit a no-scope)"], "update", ["amazing", "beast", "legend", "goat", "pro", "insane", "the best", "awesome"],
    forbid=["a crack"])
add("slang_666", "阿杰", "666666", "unknown", "666666", "number only",
    ["(streamer pulled off a 1v3)"], "update", ["nice", "awesome", "insane", "sick", "great", "amazing", "pog"],
    profile={"阿杰": "Chinese (7 of 7). Recent: '主播好厉害', '这把稳了'"})

# --- F. English / emote names: leave as is ---------------------------------
add("en_gg", "danny_mx", "gg ez", "unknown", "gg ez", "detector unsure", ["(round just ended)"], "keep", ["gg"])
add("en_kekw", "MiggyBear", "KEKW KEKW", "Spanish", "KEKW KEKW", "detector unsure",
    ["(streamer fell off the map)"], "keep", ["kekw"])
add("en_w", "Zorvax", "W streamer", "unknown", "W streamer", "detector unsure", ["(streamer won)"], "keep",
    ["w streamer", "w "])
add("en_pog", "nightowl_99", "POGGERS", "unknown", "POGGERS", "detector unsure",
    ["(streamer hit a 360 shot)"], "keep", ["pog"])

# --- G. replies / mentions -------------------------------------------------
add("reply_agree", "새벽감성", "@luquitas_ar 맞아 2페이즈 있음", "Korean", "@luquitas_ar Right, there's 2 phases",
    "mention", ["luquitas_ar: el boss tiene 2 fases"], "keep", ["2 phase", "two phase", "luquitas"])
add("reply_me_too", "pedrinhoBR", "eu tambem", "Portuguese", "Me too", "short line",
    ["danny_mx: first time here!"], "keep", ["me too", "same", "mine too", "my first", "i'm new too", "also"])
add("reply_ja_sorena", "Hikari_jp", "それな", "Japanese", "That one.", "short idiom",
    ["danny_mx: this boss is way too hard"], "update", ["right", "exactly", "same", "true", "i know", "agreed", "fr"],
    forbid=["that one"])
add("reply_ko_nado", "노을빛", "ㅇㅇ 나도", "Korean", "Ooh me", "jamo abbreviation",
    ["Syud0: 나 내일 출근함 ㅠㅠ"], "update", ["me too", "same", "yeah", "yep"])

# --- H. translator chatted instead of translating --------------------------
add("chat_reply", "고양이짱", "방장님 몇시까지 방송해요?", "Korean",
    "I'm not sure what time the stream ends, but you can check the schedule!", "answer-shaped output",
    ["(it is 1 AM)"], "update", ["until", "what time", "how long"], forbid=["not sure", "schedule"])
add("chat_reply_zh", "小明", "主播好厉害", "Chinese", "Thank you for your kind words!",
    "answer-shaped output", ["(streamer won)"], "update", ["streamer", "so good", "amazing", "you're", "skilled", "awesome"],
    forbid=["thank you"])

# --- I. mixed-language line -----------------------------------------------
add("mixed_ko_en", "kimtaewon", "이번 판 진짜 clutch 였다", "Korean", "This time it was really clutch",
    "mixed script", ["(streamer won a 1v3)"], "keep", ["clutch"])
add("mixed_tag_en", "jomar_ph", "grabe ang galing mo idol", "Tagalog", "Wow so skilled you idol",
    "mixed language", ["(streamer hit a trickshot)"], "update", ["so good", "you're", "you are", "amazing", "skilled"],
    forbid=["so skilled you"])
