"""Translation test set for GemiOppagentic bake-offs.

(lang, text, context_or_None, meaning). `meaning` is for judging only and is
never shown to a model. Korean lines come from ko_testset.py plus real chat
lines recorded in GemiOppa's history; the other languages are typical
bilingual-stream chat (Twitch / SOOP) written for this test.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ko_testset import CASES as _KO

CASES = [("Korean", k, None, g) for k, g in _KO]

CASES += [
    # real GemiOppa chat lines (from the project's review history)
    ("Korean", "좀더어그로끌려고", None, "to pull more aggro / attention"),
    ("Korean", "한국에 건즈 방송하는 유튜버가 있어요!", None, "there's a YouTuber in Korea who streams GunZ!"),
    ("Korean", "gemi다만듬?", None, "gemi, did you make them all?"),
    ("Korean", "ㅇㅇ 이거 번역되는지 봐줘", None, "yeah, check whether this translates (asking YOU)"),
    ("Korean", "ㅇㅇ그래가자", None, "yeah ok let's go"),
    ("Korean", "ㅋㅋㅋ 진짜 웃겨", None, "lol so funny"),
    ("Korean", "내전하실분계신가요", None, "anyone want to play an inhouse/private match?"),
    ("Korean", "맥콜도 가끔 먹으면 맛있잖음", None, "McCol (soda) tastes good once in a while, right"),
    ("Korean", "너라면 자주 먹어!?", None, "would YOU eat it often!?"),
    ("Korean", "그거잘잡혀!?핑문제는없어!?", None, "does it hit/register well!? no ping problems!?"),
    ("Korean", "또 또 죽었네", None, "died again, again"),
    ("Korean", "못하네", None, "(he's/you're) bad at it"),
    # subject depends on the previous line
    ("Korean", "별로 안 강함", "저 사람 어때?", "HE/they is not that strong (a person)"),
    ("Korean", "별로 안 강함", "이 총 어때?", "IT is not that strong (the gun)"),
    # stream chat (SOOP / Twitch Korean)
    ("Korean", "방장님 오늘 몇시까지 방송해요?", None, "streamer, until what time are you streaming today?"),
    ("Korean", "별풍선 100개 쏩니다 ㅋㅋ", None, "sending 100 star balloons (SOOP donation) lol"),
    ("Korean", "킹받네 진짜", None, "so infuriating / annoying, seriously"),
    ("Korean", "와 이걸 피하네", None, "wow, (they) dodged that"),
    ("Korean", "다시보기 있어요?", None, "is there a VOD / replay?"),
    ("Korean", "ㄹㅇ 개웃기네", None, "for real, so funny"),
    # Japanese
    ("Japanese", "初見です！よろしくお願いします", None, "first time here! nice to meet you"),
    ("Japanese", "今の上手すぎるwww", None, "that was way too good lol"),
    ("Japanese", "配信何時まで？", None, "until what time is the stream?"),
    ("Japanese", "草", None, "lol (grass = laughing)"),
    ("Japanese", "それな", None, "right?/exactly/I know"),
    # Chinese
    ("Chinese", "主播好厉害", None, "the streamer is so good"),
    ("Chinese", "哈哈哈笑死我了", None, "hahaha I'm dying laughing"),
    ("Chinese", "这把稳了", None, "this round is in the bag"),
    ("Chinese", "666", None, "nice / awesome (slang)"),
    # Spanish / Portuguese
    ("Spanish", "jajaja que buena jugada", None, "lol what a good play"),
    ("Spanish", "saludos desde mexico", None, "greetings from Mexico"),
    ("Spanish", "me saludas?", None, "can you give ME a shoutout?"),
    ("Portuguese", "kkkkk mano que isso", None, "lol bro what was that"),
    ("Portuguese", "salve do brasil", None, "hi/shoutout from Brazil"),
]

# ---- wider language set (added 14 Dec): typical multilingual Twitch chat ----
CASES += [
    ("Japanese", "おつかれさまでした！", None, "good work today / thanks for the stream (end of stream)"),
    ("Japanese", "ナイス！", None, "nice!"),
    ("Chinese", "这个操作太秀了", None, "that move was so flashy/skillful"),
    ("Traditional Chinese", "實況主好強", None, "the streamer is so strong/good"),
    ("Traditional Chinese", "笑死", None, "lol / dying laughing"),
    ("Traditional Chinese", "台灣觀眾報到", None, "Taiwan viewer checking in"),
    ("Spanish", "nmms que paso", None, "no way (Mexican slang) what happened"),
    ("Spanish", "eres un crack", None, "you're amazing / a pro"),
    ("Spanish", "q onda banda", None, "what's up everyone"),
    ("Portuguese", "que jogada absurda", None, "what an insane play"),
    ("Portuguese", "tmj mano", None, "got your back bro / we're together"),
    ("French", "mdr il est nul", None, "lol he's bad"),
    ("French", "trop fort le streamer", None, "the streamer is so good"),
    ("French", "c'est quoi ton rang ?", None, "what's your rank?"),
    ("French", "jsuis mort de rire", None, "I'm dying laughing"),
    ("German", "digga was war das", None, "dude what was that"),
    ("German", "Ehrenmann", None, "what a legend / real one"),
    ("German", "wie lange streamst du noch?", None, "how much longer are you streaming?"),
    ("Italian", "ahahah che giocata", None, "haha what a play"),
    ("Italian", "sei fortissimo", None, "you're really good"),
    ("Russian", "ахаха вот это да", None, "haha wow / whoa"),
    ("Russian", "какой у тебя ранг?", None, "what's your rank?"),
    ("Russian", "изи катка", None, "easy match"),
    ("Russian", "привет из Москвы", None, "hi from Moscow"),
    ("Polish", "ale akcja xD", None, "what a play xD"),
    ("Polish", "pozdro z Polski", None, "greetings from Poland"),
    ("Turkish", "helal olsun", None, "well done / respect"),
    ("Turkish", "kanka ne oldu", None, "bro what happened"),
    ("Vietnamese", "đỉnh quá anh ơi", None, "so awesome bro"),
    ("Vietnamese", "gà quá kkk", None, "so noob/bad lol"),
    ("Vietnamese", "chào mọi người từ Việt Nam", None, "hi everyone from Vietnam"),
    ("Indonesian", "wkwkwk bang jago banget", None, "lol bro you're so good"),
    ("Indonesian", "mabar yuk bang", None, "let's play together, bro"),
    ("Indonesian", "salam dari Indonesia", None, "greetings from Indonesia"),
    ("Tagalog", "grabe ang galing mo", None, "wow you're so good"),
    ("Tagalog", "shoutout naman po", None, "shoutout please"),
    ("Tagalog", "hahaha ang kulit", None, "haha so silly/playful"),
    ("Thai", "555555 ฮามาก", None, "hahaha so funny (555 = hahaha)"),
    ("Thai", "เก่งมากครับ", None, "you're very good"),
    ("Thai", "สวัสดีจากไทย", None, "hello from Thailand"),
    ("Arabic", "ههههه والله", None, "hahaha I swear"),
    ("Arabic", "تحياتي من السعودية", None, "greetings from Saudi Arabia"),
    ("Arabic", "كفو", None, "well done / legend"),
    ("Hindi", "भाई क्या खेला", None, "bro what a play"),
    ("Hindi", "bhai kya khela yaar", None, "bro what a play, man (Hinglish)"),
]
