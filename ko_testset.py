"""Korean->English test set aimed at where MT models actually break.

Built after the user's Korean friends said some translations came out weird.
The general-sentence cases were already fine, so this leans on the two things
real GunZ chat is full of and dictionaries are not: consonant-only chat
abbreviations, and gaming jargon.

Each entry is (korean, what_it_actually_means) — the gloss is for judging the
output, it is NEVER shown to the model.
"""

CASES = [
    # --- consonant-only chat abbreviations (very common, often mangled) ---
    ("ㅇㅇ",            "yeah / yep"),
    ("ㄱㄱ",            "go go / let's go"),
    ("ㅈㅅ",            "sorry (죄송)"),
    ("ㅇㅋ",            "ok"),
    ("ㄱㅅ",            "thanks (감사)"),
    ("ㄴㄴ",            "no / nope"),
    ("ㅅㄱ",            "take care / good work (수고)"),
    ("ㅂㅂ",            "bye bye"),
    ("ㅋㅋㅋ",          "lol"),
    ("ㅠㅠ",            "crying / sad face"),

    # --- gaming jargon ---
    ("어그로 끌지마",    "don't pull aggro / stop attention-seeking"),
    ("렉 걸렸어",        "I'm lagging"),
    ("팅겼어",          "I got disconnected"),
    ("고인물이네",       "you're a hardcore veteran"),
    ("뉴비임",          "I'm a newbie"),
    ("핵쓰는거 아냐?",   "isn't he using hacks/cheats?"),
    ("딜 좀 넣어",       "deal some damage"),
    ("한판 더?",        "one more round?"),
    ("방 팠어",         "I made a room (game lobby)"),
    ("클랜 들어올래?",   "wanna join the clan?"),

    # --- casual endings / real chat phrasing ---
    ("배고픔",          "I'm hungry (noun-ending casual style)"),
    ("가야됨",          "gotta go"),
    ("잘한다",          "nice / you're good"),
    ("어디감?",         "where'd you go?"),
    ("나 지금 접속중",   "I'm online right now"),
]
