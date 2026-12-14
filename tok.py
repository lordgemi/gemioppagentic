# -*- coding: utf-8 -*-
import os, sys, io, json, urllib.request
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
KEY = os.environ["GK"]; M = "gemini-2.5-flash-lite"
U = f"https://generativelanguage.googleapis.com/v1beta/models/{M}:generateContent"
def call(sys_p, user_p):
    b = {"systemInstruction":{"parts":[{"text":sys_p}]},
         "contents":[{"parts":[{"text":user_p}]}],
         "generationConfig":{"temperature":0.2,"maxOutputTokens":400}}
    r = urllib.request.Request(U, data=json.dumps(b).encode(), method="POST",
        headers={"x-goog-api-key":KEY,"Content-Type":"application/json"})
    with urllib.request.urlopen(r, timeout=45) as resp: d=json.loads(resp.read().decode())
    u=d.get("usageMetadata",{})
    out="".join(p.get("text","") for c in d.get("candidates",[]) for p in c.get("content",{}).get("parts",[]))
    return out.strip(), u.get("promptTokenCount",0), u.get("candidatesTokenCount",0)

TRANSLATE_SYS = ("You translate Korean video-game chat into casual English. "
  "Players type without spaces and use gaming slang. Latin words are usually "
  "player names - keep them verbatim. Output ONLY the translation.")
CHECK_SYS = ("You check a machine translation of Korean video-game chat. "
  "If the English is already accurate, reply exactly OK. Otherwise reply with "
  "the corrected English only. Nothing else.")
LINES = [("gemi 다 만듬?", "Got the gemi all done?"),
         ("그거 잘 잡혀!? 핑 문제는 없어!?", "Is it registering properly!? No ping issues?!"),
         ("방 팠어", "I made a new room."),
         ("내전 할 사람?", "Who's playing a skirmish?"),
         ("맥콜도 가끔 먹으면 맛있잖음", "It's pretty tasty if you drink McCol from time to time too.")]
ti=to=ci=co=0; oks=0
for ko, draft in LINES:
    a,pi,po = call(TRANSLATE_SYS, ko);            ti+=pi; to+=po
    b,qi,qo = call(CHECK_SYS, f"Korean: {ko}\nEnglish: {draft}"); ci+=qi; co+=qo
    oks += b.strip().upper().startswith("OK")
    print(f"  {ko}\n     translate: {a!r}  [{pi} in / {po} out]\n     check    : {b!r}  [{qi} in / {qo} out]")
n=len(LINES)
print(f"\n  TRANSLATE mode : {ti} in + {to} out = {ti+to} tokens for {n} lines")
print(f"  CHECK mode     : {ci} in + {co} out = {ci+co} tokens for {n} lines")
print(f"  check said OK  : {oks}/{n} (a correction was NOT needed)")
