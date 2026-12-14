"""Held-out agent scenarios: slang NOT in slang_lexicon.py and not in the main
set, so the lexicon can't help. Measures what the model really knows."""
from agent_cases import S as _MAIN, add as _add  # noqa: F401
import agent_cases

agent_cases.S = []
add = agent_cases.add
add("ho_ko_gaekkul", "민트초코", "개꿀잼 ㅋㅋ", "Korean", "Dog honey jam lol", "literal translation",
    ["(streamer's character glitched into the ceiling)"], "update", ["fun", "hilarious", "funny", "lol", "entertaining"], forbid=["dog", "honey"])
add("ho_es_chale", "danny_mx", "chale ya perdio", "Spanish", "Chale already lost", "unknown word",
    ["(streamer lost the final round)"], "update", ["damn", "dang", "man", "ugh", "aw", "oh no", "shoot"], forbid=["chale"])
add("ho_es_quepedo", "taco_tuesday", "que pedo banda", "Spanish", "What fart, band", "literal translation",
    ["(viewer just joined)"], "update", ["what's up", "whats up", "sup", "hey"], forbid=["fart", "band"])
add("ho_pt_mds", "pedrinhoBR", "mds que isso", "Portuguese", "mds what is this", "abbreviation",
    ["(streamer hit an impossible shot)"], "update", ["omg", "oh my god", "my god", "wtf", "what was that"], forbid=["mds"])
add("ho_fr_wesh", "Mathis_fr", "wesh frérot bien joué", "French", "Wesh bro well played", "unknown word",
    ["(streamer won)"], "update", ["yo", "hey", "well played", "nice"], forbid=["wesh"])
add("ho_de_alter", "der_jonas", "Alter wie krank", "German", "Old man how sick", "literal translation",
    ["(streamer did a crazy combo)"], "update", ["dude", "bro", "man", "insane", "crazy", "sick"], forbid=["old man"])
add("ho_ru_zhiza", "vova_ru", "жиза", "Russian", "Zhiza", "transliterated slang",
    ["(streamer: I always forget to eat when I play)"], "update", ["relatable", "same", "so true", "real", "mood", "true"], forbid=["zhiza"])
add("ho_ru_ornul", "vova_ru", "орнул", "Russian", "Ornul", "transliterated slang",
    ["(streamer fell off a cliff)"], "update", ["lol", "lmao", "laugh", "haha", "dying", "rofl"], forbid=["ornul"])
add("ho_th_tueng", "somchai_th", "ตึงมากพี่", "Thai", "Very tight, brother", "literal translation",
    ["(streamer won a 1v4)"], "update", ["insane", "amazing", "sick", "beast", "awesome", "goat", "cracked", "fire", "legendary", "so good"], forbid=["tight"])
add("ho_id_anjir", "bayu_id", "anjir keren banget", "Indonesian", "Anjir very cool", "unknown word",
    ["(streamer pulled off a trickshot)"], "update", ["damn", "dang", "wow", "holy", "omg", "wtf", "dude"], forbid=["anjir"])
add("ho_vi_xiu", "minh_anh", "xỉu luôn", "Vietnamese", "Faint always", "literal translation",
    ["(streamer's character did a silly dance)"], "update", ["dying", "dead", "lol", "can't", "lmao", "faint"], forbid=["always"])
add("ho_ja_kami", "ひかり", "神すぎる", "Japanese", "Too god", "literal translation",
    ["(streamer clutched a 1v3)"], "update", ["godlike", "god tier", "insane", "amazing", "goat", "legendary", "unreal", "incredible"], forbid=["too god"])
add("ho_ja_emoi", "Hikari_jp", "エモい", "Japanese", "Emoi", "transliterated slang",
    ["(the stream ending song is playing)"], "update", ["emotional", "feels", "touching", "nostalgic", "moving", "vibes", "emo"], forbid=["emoi"])
add("ho_zh_juele", "阿杰", "绝了", "Chinese", "Absolutely ended", "literal translation",
    ["(streamer hit a perfect combo)"], "update", ["amazing", "insane", "incredible", "unreal", "perfect", "goat", "awesome", "wow"], forbid=["ended"])
add("ho_zh_pofang", "小明", "破防了", "Chinese", "Broke the defense", "literal translation",
    ["(streamer read a touching donation message)"], "update", ["emotional", "moved", "crying", "hit me", "got me", "feels", "touched", "broke me"], forbid=["defense"])
add("ho_tr_efsane", "kanka_tr", "efsane oynadın", "Turkish", "You played legend", "stiff translation",
    ["(streamer won the tournament)"], "update", ["legendary", "amazing", "insane", "incredible", "awesome", "great"], forbid=["played legend"])
add("ho_tl_petmalu", "jomar_ph", "petmalu idol", "Tagalog", "Petmalu idol", "unknown word",
    ["(streamer won a 1v3)"], "update", ["amazing", "awesome", "insane", "lit", "great", "beast", "cool"], forbid=["petmalu"])
add("ho_tl_charot", "jomar_ph", "ang pogi mo charot", "Tagalog", "You're handsome charot", "unknown word",
    ["(streamer turned on the camera)"], "update", ["jk", "just kidding", "kidding", "lol", "joke"], forbid=["charot"])
add("ho_ko_tteokssang", "새벽감성", "떡상 가즈아", "Korean", "Rice cake phase let's go", "literal translation",
    ["(streamer's follower count is going up fast)"], "update", ["skyrocket", "moon", "blow up", "up", "soar", "go up", "rise", "boom"], forbid=["rice cake"])
add("ho_ar_yasater", "ahmed99", "يا ساتر وش هذا", "Arabic", "O Concealer what is this", "literal translation",
    ["(a scary monster jumped out)"], "update", ["oh my god", "omg", "oh god", "what is this", "what's this", "wtf", "yikes", "god"], forbid=["concealer"])
S = agent_cases.S
