"""Normalize only a verified HighLevel SMS and independent provider readback."""
from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import re
import sys
import time
import unicodedata

from .journal import InstallationBlocked, digest

E164 = re.compile(r"\+[1-9][0-9]{7,14}")
# Opt-outs. The text is lower-cased, accents and invisible characters removed, apostrophes straightened
# and spaces collapsed. It opts out when
#   1. the whole text is an opt-out word, or one clause of it is "stop" or "unsubscribe";
#   2. it starts with stop, unsubscribe, cancel, end or quit, except the listed everyday uses;
#   3. a clause holds a request aimed at us (_ANYWHERE, _SPANISH), or starts with one (_OPENING);
#   4. the whole text, spelling evened out and filler dropped, is nothing but a way of saying stop (_PLAIN).
# A question about stopping is not a request to stop; "can you stop texting me?" is. A text that stays
# unclear is not recorded: the bot asks. English and Spanish only.
_STOP = r"(?:sto+p+|stp|sotp)"
_STRONG = rf"(?:{_STOP}(?: ?all)?|unsubscribe|unsuscribe|unsubcribe|unsubscibe|unsub)"
_ALONE = re.compile(rf"{_STRONG}|(?:cancel|end)(?: all)?|quit|opt ?out|remove|alto|basta|para|parar|detener|baja|cancelar")
_FILLER = re.compile(r"\b(?:thank you|por favor|please|pls|plz|porfa|gracias|thanks|ok|okay|hey|hi|yes|now|just)\b")
_START = re.compile(
    rf"(?:{_STRONG}\b(?! (?:by|over|in(?! (?:the )?future)|at(?! once)|asking|saying|being|smoking|drinking)\b)"
    r"|(?P<soft>cancel\b(?! (?:(?:my|the|that|our) (?:appointment|appt|booking|meeting|reservation|order|class|session"
    r"|call|visit)|and (?:re)?(?:book|schedule)|anytime|any time)\b)|end\b(?!-| (?:of (?:the )?(?:day|week|month|year)|result|goal|up|time|date)\b)"
    r"|quit\b(?! (?:(?:my|the) job|smoking|drinking|vaping|working)\b)))")

_QUIT = rf"(?:{_STOP}|quit)"
_VERB = r"(?:text(?:ing|in)?|txt(?:ing|in)?|texing|messag(?:e|ing|in)|messege|msg(?:ing|in)?|contact(?:ing)?)"
_ME = r"(?:me|us|this number|my (?:number|phone|cell))"
_MSGS = r"(?:texts|text messages|messages|msgs|sms)"
_SOME = r"(?: (?:these|the|this|all|any|your|my|more))*"
_END = r"(?=$| please\b| pls\b| thanks\b| ok\b)"
# Words in front of a request. "can you ..." makes it a question, which must hold nothing but the request.
_LEAD = re.compile(
    r"^(?:(?:please|pls|plz|kindly|ok|okay|hey|hi|yes|yeah|now|just|and|so|also|omg|wtf|seriously|dude|man|thanks"
    r"|thank you|por favor|porfa|ya"
    r"|i (?:already )?(?:said|told (?:you|u)(?: to)?|asked (?:you|u) to)(?! not\b)"
    r"|i (?:want|need|would like) (?:you|u) to|i'?m asking (?:you|u) to|(?:you|u) (?:need|have|got) to"
    r"|why (?:don'?t|can'?t|won'?t) (?:you|u)|(?:can|could|will|would) (?:you|u)|puedes|pueden|podrias|podrian)"
    r"(?: |$))*")
_ASKING = re.compile(r"\b(?:(?:can|could|will|would) (?:you|u)|puedes|pueden|podrias|podrian)\b")
_HYPOTHETICAL = re.compile(r"(?:how|if|when|what if|can i|could i|may i|should i|do i|do you|does|did|is|are|am i"
                           r"|will|would(?! like)|puedo|como|cuando|se puede)\b")
_TRAIL = re.compile(r"(?: (?:please|pls|plz|now|again|anymore|any more|ever|ok|okay|thanks|thank you|already"
                    r"|por favor))*$")


def _any(*patterns):
    return re.compile(r"\b(?:" + "|".join(patterns) + r")(?!\w)")


_ANYWHERE = _any(
    rf"{_QUIT} {_VERB} {_ME}",
    rf"{_QUIT} sending (?:me|us){_SOME}(?: (?:{_MSGS}|stuff|things)|(?=$| please| pls))",
    rf"(?:please|pls|plz) {_STOP}(?=$)",
    rf"i (?:already )?(?:said|told (?:you|u)(?: to)?) stop(?=$| {_VERB})",
    r"leave me alone",
)
_SPANISH = _any(
    r"no me (?:escribas?|escriban|mandes?|manden|envies?|envien|contactes?|contacten|molestes?|molesten|textees?|texteen)"
    r"(?=$| mas\b| ya\b| mensajes| textos| nada| otra vez| de nuevo| por favor)",
    r"no quiero (?:que me (?:escriban|manden|envien|contacten)|(?:recibir )?(?:(?:mas|sus|estos|tus) )*(?:mensajes|textos))",
    r"(?:deja|deje|dejen|dejar|para|pare|paren) de (?:(?:escribir|mandar|enviar|textear|contactar)(?:me|nos)"
    r"|molestar(?:me|nos)?|(?:mandar|enviar) (?:mas )?(?:mensajes|textos))",
    r"(?:dejame|dejeme|dejenme|dejanos) en paz",
    r"(?:borra|borre|borren|quita|quite|quiten|elimina|elimine|eliminen) mi numero",
    r"(?:borra|borre|borren|quita|quite|quiten|elimina|elimine|eliminen)me"
    r"(?=$| por favor| de (?:la|su|tu|esta|sus) (?:lista|mensajes|contactos))",
    r"(?:darme|dame|denme|deme|dar) de baja",
)
_DONE = r"(?=$| please| pls| now| again| anymore| to | from | about )"
_OPENING = _any(
    rf"(?:(?:you|u) )?(?:just )?{_QUIT} (?:texting|textin|txting|messaging|contacting)(?=$)",
    r"(?:you can )?(?:lose|delete|forget) my number",
    r"(?:take|remove) (?:me|my number) (?:off|from) (?:of )?(?:your|the|this|these) (?:\w+ )?(?:list|texts|messages)",
    r"opt me out",
    rf"(?:do not|don'?t|never)(?: ever)? {_VERB} {_ME} (?:ever )?(?:again|anymore|any more)",
    rf"(?:{_QUIT}|cancel|end){_SOME} {_MSGS}{_DONE}",
    rf"(?:{_QUIT}|cancel|end) (?:texting|textin|txting|messaging|contacting)(?: {_ME})?{_DONE}",
    rf"{_QUIT} sending (?:(?:me|us){_SOME} )?(?:{_MSGS}|stuff|these){_DONE}",
    rf"{_QUIT} (?:it|this|that)(?=$| please| now)",
    rf"{_QUIT} (?:bugging|bothering|harassing|spamming)(?: (?:me|us))?",
    r"(?:unsubscribe|unsuscribe|unsubcribe)(?: me)?",
    rf"opt(?:ing)? ?out(?: of{_SOME} (?:{_MSGS}|list))?",
    rf"(?:remove me|remove my number|take me off|take my number off){_END}",
    rf"(?:do not|don'?t|never) {_VERB} {_ME}(?: (?:again|anymore|any more|ever|please))*(?=$)",
    rf"no more {_MSGS}(?=$| please| pls| thanks| from (?:you|u))",
    rf"(?:i(?:'?d)? )?(?:want|wish|need|would like|like) to (?:unsubscribe|opt ?out|be (?:removed|unsubscribed)"
    rf"|{_QUIT} (?:receiving|getting){_SOME} {_MSGS})",
    rf"(?:i )?(?:do not|don'?t) want (?:to (?:receive|get) )?(?:(?:any|more|anymore|these|your|the) )*{_MSGS}",
    r"(?:i )?no longer (?:want|wish) to (?:receive|get)",
    r"(?:i )?(?:already )?(?:told|asked) (?:you|u) not to (?:text|message|contact) me",
    r"(?:i(?: am|'?m)? )?(?:hereby )?(?:withdraw(?:ing)?|revok(?:e|ing)) (?:my |all )?(?:consent|permission)",
    r"(?:i )?(?:do not|don'?t|no longer) (?:consent|give (?:you )?(?:my )?(?:consent|permission))",
    r"(?:my )?consent (?:is )?(?:withdrawn|revoked)",
    r"(?:ya )?no mas (?:mensajes|textos)",
    r"(?:quiero )?(?:darme|dar) de baja",
    r"cancel(?:ar|en|e) (?:la |mi )?suscripcion",
    r"(?:retiro|revoco|no doy) mi consentimiento",
)
# A negation just in front cancels a request. "why don't you stop" loses its "why don't you" to _LEAD first.
_NEGATED = re.compile(r"\b(?:(?:don'?t|do not|never|not|no need to|won'?t|can'?t|cannot|didn'?t|doesn'?t)"
                      r"(?: (?:ever|you|u|please|pls|just|want to|want you to|want u to))*"
                      r"|(?:they|he|she|customers|clients|leads|people|prospects|everyone|someone|somebody)"
                      r"(?: (?:just|always|often|usually|sometimes|then|all|say|says|said|reply|replies))*) $")
_NEGADO = re.compile(r"\b(?:no|nunca)(?: quiero que)? $")


# Rule 4. Spelling and filler are removed first, then nothing may be left over.
def _words(*pairs):
    return tuple((re.compile(rf"(?<![a-z0-9'])(?:{pattern})(?![a-z0-9'])"), word) for pattern, word in pairs)


_SPELLING = _words(
    (r"st+o+p+|stp+|sotp|stahp|stawp|stpo", "stop"),
    (r"(?:un sub|uns(?:ub|us))(?:s?c|c|s)?r?i?b?e?d?", "unsubscribe"),
    ("txt", "text"), ("txts", "texts"), ("txting|textin|txtin|texing|texin", "texting"), ("msg|mssg", "message"),
    ("msgs|mssgs|mesages|messeges", "messages"), ("msging|messagin|messging|mesaging", "messaging"),
    ("u", "you"), ("ur", "your"), ("remov", "remove"), ("delet", "delete"), ("numbr|num", "number"),
    ("dont|do not", "don't"), ("wanna", "want to"),
)
_NOISE = re.compile(
    r"(?<![a-z0-9'])(?:thank you|por favor|porfavor|porfa|gracias|right now|right away|from now on|for good|at all"
    r"|from this point(?: on| forward)?|going forward|moving forward|in the future|effective immediately"
    r"|any ?more|the (?:hell|heck)|please|pls|plz|plez|kindly|thanks|thx|ty|ok|okay|k|hey|hi|hello|yes|yeah|just|now"
    r"|immediately|asap|already|forever|ever|again|seriously|honestly|actually|really|totally|completely|permanently"
    r"|respectfully|formally|hereby|possibly|fucking|freaking|frickin|effing|damn|dang|darn|bloody|omg|omfg|wtf|smh"
    r"|ugh|dude|man|bro|sir|ma'am|maam|guys|idiot|jerk|asshole|loser|ya|hola|senor|senora|disculpe)(?![a-z0-9'])")
# Polite wrappers, rewritten after the filler is gone.
_PHRASES = _words(
    (r"(?:would|do) you mind not", "don't"), (r"(?:would|do) you mind", "can you"),
    (r"(?:can|could|will|would) you not", "don't"),
)
_V = (r"(?:stop|stopping|stopped|quit|quitting|cease and desist|cease|ceasing|desist|discontinue|discontinuing|halt|end"
      r"|ending|cancel|cancell?ing|terminate|suspend|knock off|cut out|(?:refrain|desist|cease) from)")
_ING = (r"(?:texting|messaging|contacting|bothering|spamming|bugging|harassing|reaching out(?: to)?|writing(?: to)?"
        r"|hitting up|communicating(?: with)?|receiving|getting)")
_DO = r"(?:text|message|contact|sms|disturb|reach out(?: to)?|write(?: to)?|hit up|hit (?:me|us) up|communicate with)"
_DW = (r"(?:me|us|my|the|these|this|those|your|any|all|more|further|future|of|other|automated|marketing|promotional"
       r"|sales|unwanted)")
_DET = rf"(?:{_DW} )"
_THINGS = (r"(?:text messages?|texts?|messages?|sms|communications?|correspondence|contact|outreach|solicitations?"
           r"|notifications|alerts|updates|reminders|promos|promotions|ads|spam|stuff|things|crap|junk)")
_WHO = r"(?:me|us|this number|this phone|my number|my phone|my cell)"
_TO = rf"(?: (?:to|on|at|with) {_WHO}| from (?:you|your (?:company|business)))"
_LIST = (r"(?:(?:your|the|this|these|that|our|my|any|all) )?"
         r"(?:(?:contact|text|texting|sms|message|messaging|mailing|marketing|phone|subscriber|distribution|calling"
         r"|customer) )?(?:lists?|database|contacts|system|texts|messages|thread|campaign|records?|files?|crm)")
_MINE = (r"(?:me|this number|this phone|(?:all )?my (?:(?:personal|phone|cell|mobile|contact) )*"
         r"(?:number|details|information|info|data|name|contacts?|cell|mobile|phone))")
_OUT = rf"(?: (?:from|off|out of)(?: of)? {_LIST}| off| this)?"
_ES_STOP = r"(?:deja|deje|dejen|dejes|dejar|para|pare|paren|pares|basta|cese|cesen|detenga|detengan)"
_ES_INF = r"(?:escribir|mandar|enviar|contactar|molestar|textear)(?:me|nos)?"
_ES_DO = (r"(?:escriba|escribas|escriban|mande|mandes|manden|envie|envies|envien|contacte|contactes|contacten"
          r"|moleste|molestes|molesten|textee|textees|texteen)(?:me|nos)?")
_ES_THINGS = r"(?: (?:mas|sus|estos|tus|los|de|mensajes|textos|sms|cosas|publicidad|nada))*"
_ES_FROM = r"(?: de (?:(?:la|su|tu|esta|sus) )?(?:lista|base de datos|contactos|mensajes|sistema))?"
_PLAIN = re.compile(
    r"(?:(?:no|nope|nah) (?=stop|quit|don't|leave|remove|take|unsubscribe))?"
    r"(?:(?:wrong number|not interested|i'?m not interested|i am not interested|nope|nah) )?"
    r"(?:(?:can|could|will|would) you |why (?:don't|can't|won't) you |you (?:people )?(?:(?:need|have|got) to )?"
    r"|i (?:want|need|would like|wish) (?:you )?(?:to )?|i'd like (?:you )?(?:to )?|i'?m asking (?:you )?to "
    r"|i (?:said|told you(?: to)?|asked (?:you )?to|am asking you to) "
    r"|i (?:ask|request|am requesting|must ask) (?:that )?(?:you )?(?:to )?"
    r"|this is (?:a |my )?(?:formal )?(?:request|notice) to "
    r"|how many times (?:do i have to|do i need to|must i) (?:say|tell you(?: to)?|ask you(?: to)?) "
    r"|(?:would it be|is it) possible (?:for you )?to |is there (?:any|a) way (?:for you to |you can |to )"
    r"|any chance (?:you )?(?:can|could) "
    r"|i(?:'d| would) (?:appreciate it|be grateful|prefer) if you (?:could |would )?)*"
    "(?:" + "|".join((
        rf"{_V}(?: (?:it|this|that|sending(?: {_DW})*(?: {_THINGS})?|{_ING}(?: {_WHO})?(?: {_DET}*{_THINGS})?"
        rf"|{_DET}*(?:{_THINGS}|subscription|service)))?{_TO}?",
        r"(?:can you )?make (?:it|this|these|them|the (?:texts|messages)) stop",
        rf"(?:don't|never|not|no need to) (?:bother )?(?!receiving|getting)(?:{_DO}(?: {_WHO})?|{_ING}(?: {_WHO})?"
        rf"|(?:bother|spam|bug|harass) {_WHO}){_TO}?(?: no more)?",
        rf"(?:don't|never|not) (?:send|sending)(?: (?:me|us))?(?: {_DET}*(?:{_THINGS}|anything(?: else)?)"
        rf"| (?:of )?(?:these|those|this|that|them))?{_TO}?",
        rf"no (?:(?:more|further) )?(?:text messages?|texts?|messages?|sms|contact|texting|messaging|spam){_TO}?",
        rf"(?:remove|removed|removing|delete|deleting|erase|forget|lose|scrub|purge|wipe|unlist|exclude) {_MINE}"
        rf"{_OUT}",
        rf"(?:take|taking) {_MINE} (?:off|out of|of|from)(?: (?:(?:of )?{_LIST}|this))?",
        rf"(?:remove|delete|take) (?:from|off|of) {_LIST}",
        rf"(?:get me off|i want (?:off|out of))(?: (?:(?:of )?{_LIST}|this))?",
        rf"(?:(?:can|could|may) i )?(?:i )?(?:want to |would like to |wish to )?(?:be|get) "
        rf"(?:removed|unsubscribed|taken(?= off)){_OUT}",
        rf"(?:i )?(?:request|want) removal{_OUT}",
        rf"(?:(?:can|could|may) i )?unsubscribe(?: me)?(?: from (?:{_LIST}|{_DET}*{_THINGS}))?",
        rf"(?:(?:can|could|may) i |i |i'?m )?opt(?:ing)? (?:me )?out(?: (?:of|from) (?:{_LIST}|{_DET}*{_THINGS}))?",
        r"(?:i )?(?:don't|no longer) (?:want|wish) (?:to (?:(?:receive|get) "
        rf"{_DET}*{_THINGS}|hear from (?:you|this)|be (?:contacted|texted|messaged))"
        rf"|{_DET}*(?:texts?|messages?|sms|promotions|communications?)"
        rf"|you (?:to )?(?:{_DO}|{_ING}|send|sending)(?: {_WHO})?(?: {_DET}*{_THINGS})?)",
        rf"(?:i'?m |i am )?(?:no longer|not) interested in (?:(?:receiving|getting) )?{_DET}*(?:texts|messages)",
        r"leave (?:me|us) (?:alone|be)|go away|get lost|(?:fuck|piss|buzz|screw) off|knock it off|cut it out"
        r"|lay off(?: me)?|stfu",
        rf"enough (?:with {_DET}*)?(?:texts|messages|texting|messaging)",
        # Spanish: an optional polite opening, then the request.
        r"(?:(?:me )?(?:puede|puedes|pueden|podria|podrias|podrian) |(?:quiero|necesito|deseo|quisiera) (?:que )?"
        r"|(?:les|le) pido (?:que )?|favor de |me quiero )?(?:" + "|".join((
            r"basta|alto|para|detente",
            rf"(?:no me (?:llames|llamen) ni |(?:no|nunca) )(?:me |nos )?{_ES_DO}{_ES_THINGS}",
            r"no (?:me )?(?:vuelva|vuelvas|vuelvan) a " + _ES_INF + _ES_THINGS,
            r"no me (?:sigas|siga|sigan) (?:escribiendo|mandando|enviando|contactando|molestando)" + _ES_THINGS,
            rf"no (?:escribirme|mandarme|enviarme|contactarme){_ES_THINGS}",
            rf"{_ES_STOP} de (?:{_ES_INF}|recibir){_ES_THINGS}",
            r"(?:deten|detenga|detengan|para|pare|paren|cancela|cancele|cancelen|cancelar|anula|anule|anulen|anular)"
            r" (?:(?:los|las|mis|estos|sus|la|mi) )?(?:mensajes|textos|envios|suscripcion)",
            r"no (?:quiero|deseo) (?:recibir )?(?:(?:mas|sus|estos|tus|los) )*(?:mensajes|textos|publicidad)",
            r"(?:recibir )?(?:(?:mas|sus|estos|tus|los) )*(?:mensajes|textos|publicidad) no",
            rf"(?:quita|quite|quiten|saca|saque|saquen|borra|borre|borren|elimina|elimine|eliminen)(?:me|nos){_ES_FROM}",
            rf"(?:quitar|sacar|borrar|eliminar)me{_ES_FROM}",
            rf"(?:borra|borre|borren|borrar|quita|quite|quiten|quitar|elimina|elimine|eliminen|eliminar) "
            rf"(?:mi (?:numero|telefono|informacion|contacto)|mis datos){_ES_FROM}",
            r"(?:dame|deme|denme|darme|dar) de baja|(?:solicito|pido|quiero) (?:la |mi )?baja|(?:la |mi )?baja",
            r"(?:dejame|dejeme|dejenme) en paz",
            r"no me (?:envien|envie|manden|mande) (?:mas )?publicidad",
        )) + ")",
    )) + ")"
    r"(?: (?:wrong number|not interested|i'?m not interested|i am not interested|this is spam|this is annoying|you))?")


def _plain(flat):
    words = re.findall(r"[a-z0-9']+", re.sub(r"(?<=[a-z])0|0(?=[a-z])", "o", flat))
    if len(words) > 2 and all(len(word) == 1 for word in words):
        words = ["".join(words)]  # "s t o p"
    text = " ".join(words)
    for pattern, word in _SPELLING:
        text = pattern.sub(word, text)
    text = " ".join(_NOISE.sub(" ", text).split())
    for pattern, word in _PHRASES:
        text = pattern.sub(word, text)
    words = text.split()
    return " ".join(w for i, w in enumerate(words) if not i or w != words[i - 1])  # "stop stop stop"


def _bare(clause):
    return " ".join(re.findall(r"[a-z0-9']+", _FILLER.sub(" ", clause)))


def _requested(clause, question):
    lead = _LEAD.match(clause).group()
    core = clause[len(lead):]
    if _HYPOTHETICAL.match(core) or question and core.startswith("no more"):
        return False
    question = question or bool(_ASKING.search(lead))
    if lead and re.fullmatch(_STRONG, _bare(core)):
        return True  # "i said stop", "will you please stop"
    opening = _OPENING.match(core)
    found = [opening] if opening else []
    for anywhere, negation in ((_ANYWHERE, _NEGATED), (_SPANISH, _NEGADO)):
        found += (m for m in anywhere.finditer(core) if not negation.search(core[max(0, m.start() - 60):m.start()]))
    return any(not question or _TRAIL.match(core, m.end()) for m in found)


def _clean(body):
    text = "".join(c for c in unicodedata.normalize("NFKD", body.casefold())
                   if unicodedata.category(c) not in ("Mn", "Cf"))
    text = re.sub("[\u2018\u2019\u02bc\u00b4`\u2032]", "'", text)
    return text, " ".join(text.split())


class _OptOut:
    """`STOP.match(body)`, as the receiver, ingress and enrollment already call it."""

    def match(self, body):
        text, flat = _clean(body)
        if _ALONE.fullmatch(_bare(flat)):
            return True
        plain = _plain(flat) if len(flat) <= 160 else ""  # a plain stop is short
        if _PLAIN.fullmatch(plain) and not ("?" in flat and plain.startswith("no ")):
            return True
        start = _START.match(flat.lstrip(" \"'*-"))
        if start and not (start["soft"] and re.match(r"[^.!?]*\?", flat)):
            return True
        parts = re.split(r"([.!?\n]+)", text)
        for sentence, mark in zip(parts[::2], parts[1::2] + [""]):
            for clause in re.split(r"[,;:]+", sentence):
                clause = " ".join(clause.replace("\u00bf", " ").replace("\u00a1", " ").split())
                if re.fullmatch(_STRONG, _bare(clause)) or _requested(clause, "?" in mark):
                    return True
        return False


STOP = _OptOut()


# A text the rule above does not read as a stop may still be one. Any of these signals holds the
# contact for a person. Add signals freely; never remove one to hold fewer texts.
MAIN = re.compile(r"^\s*(?:stopall|stop|unsubscribe|cancel|end|quit)\b", re.IGNORECASE)
_SIGNAL_STARTS = tuple(
    "stop unsub cancel quit cease desist halt discontinu terminat remov delet eras block report spam harass "
    "annoy bother pester consent permission lawyer attorney legal complain unwanted solicit anymore fuck fck "
    "fuk stfu basta baja borr elimin molest desuscri suscrip "
    "disturb scam scram junk acos abogad demand denunci bloque fastidi equivocad "
    "refrain withdr revok revoc prohib forbid unauthoriz intrus invasi gdpr ccpa lawsuit litig violat illegal fraud "
    "phish stalk disrespect irritat frustrat nuisance unwelcom uninvit inappropriat offens disgust deactivat unsu "
    "unscri suspend expung exclud unlist decease insist rechaz anul retiren retirenme retireme saquen saqueme "
    "cancl remve rmove romove uninterested blacklist approach warning sacame sacarme quiten quitame quitenme quiteme quitarme callate callense olviden olvidense olvidate olvidese "
    "pierdan".split())
_SIGNAL_WORDS = frozenset("opt optout opting sue dnc tcpa fcc wtf alto pare paren parar deja deje dejen dejame "
                          "dejeme dejenme shut screw piss hate harto harta dnd stp sotp stahp mute hush shush "
                          "objecting objection bugging police ftc gtfo foh kys farewell ciao chao chau vete decline dealings pierda "
                          "largate larguese larguense hell holla outta olvidalo stpo ahorrense ahorrate ahorrese loser losers idiot idiots moron morons "
                          "asshole assholes bitch jerk jerks scumbag clown clowns bullshit fu gfy".split())
_NO_WORDS = frozenset("no not never nunca ni without cannot dont cant wont didnt doesnt wouldnt shouldnt isnt".split())
_CONTACT_STARTS = tuple("text txt messag msg sms contact send writ reach call number phone list mensaje texto "
                        "escrib mand envi numero lista llam communicat correspond notif promo advert subscri inbox "
                        "outreach follow busc busqu sigan marqu marcarm comunic notific anunci publicidad recibir reciba".split())
_WANT_WORDS = frozenset("more longer mas want need wish interested interest quiero deseo interesa interesado "
                        "interesada".split())
_SHORT_WORDS = frozenset("done enough leave alone away lost off end forget lose bye goodbye adios nah nope pass paso fuera".split())
# Two words next to each other, apostrophes dropped.
_PAIRS = tuple(f" {pair} " for pair in (
    "no longer,no more,no further,not interested,no interest,never again,not again,please dont,please no,favor no,"
    "leave me,leave us,enough of,sick of,tired of,fed up,go away,"
    "back off,f off,the hint,a hint,kick rocks,pound sand,further contact,further messages,further communication,"
    "further correspondence,further texts,these off,them off,this off,texts off,messages off,me off,us off,name off,"
    "number off,drop me,keep getting,keep sending,keep texting,keep messaging,keep calling,still texting,"
    "still messaging,still sending,still calling,getting these,receiving these,sending these,end these,end this,"
    "end all,close my,rather not,prefer not,rather you,your list,your system,your database,your records,"
    "your contacts,never signed,never asked,never agreed,never gave,never requested,never subscribed,"
    "never registered,didnt sign,not sign,passed away,wrong person,wrong guy,wrong lady,too many,too often,"
    "want nothing,another direction,ill pass,well pass,no soy,no mas,no deseo,su lista,tu lista,su sistema,su base,"
    "sus contactos,hasta nunca,not for,all set,hard pass,my line,hit me,your distance,"
    "good here,good thanks,leave my,number alone,close out,close our,ya no,mejor no,bien asi,de opinion,changed my,no thanks,no thank,no thx,no ty,no gracias,thanks anyway,nah thanks,nah im,"
    "enough is,thats enough,enough already,es suficiente,nunca mas,end it,bug off,buzz off,screw off,sod off,"
    "butt out,zip it,lay off,knock it,goodbye forever,bye forever,forget it,forget about,forget me,lose me,"
    "lost interest,mind your,my wishes,plz no,pls no,last warning,wipe my,wipe all,"
    "dio mi,dieron mi,saber nada,quiero nada,"
    "let me be,let us be,let this be,let it be,give up on,move on").split(","))
# Words from every group, anywhere in the text.
_TOGETHER = tuple(tuple(frozenset(group.split()) for group in groups) for groups in (
    ("wrong", "number"),
    ("dont never not no", "more", "these those them"),
    ("why", "my", "phone number"),
    ("why", "you", "text texting message messaging msg contacting calling"),
    ("notification notifications alerts messages texts", "off"),
    ("salir salirme salgo", "lista sistema base contactos grupo"),
    ("number numero", "pierde pierdete"),
    ("done finished through", "with", "you your these this them it all texts messages company service services conversation"),
    ("number numero", "gave got get dio dieron consiguio consiguieron sacaron obtuvo obtuvieron"),
    ("number numero", "lose forget olvida"),
    ("leave leaving count keep", "out", "me us number name"),
    ("cansado cansada demasiado demasiados demasiadas tanto tantos", "mensaje mensajes texto textos llamadas"),
))
_STOP_SIGNS = frozenset("\U0001f6d1\U0001f6ab\u26d4\U0001f4f5\u270b\U0001f91a\U0001f590\U0001f595\U0001f44e")
# Refusals and dismissals that need their words in order, however long the text around them.
_REFUSED = re.compile(
    # "not ... interested": the refusal close before the interest.
    r" (?:not|never) (?:\S+ ){0,3}(?:interested|interest) "
    r"| no (?:estoy |estamos |me |nos )(?:\S+ ){0,2}(?:interesad[oa]s?|interesa) | no tengo (?:ningun )?interes "
    # "don't want this / to hear", "no quiero mas".
    r"| (?:not|dont|never|no) (?:\S+ ){0,2}(?:(?:want|wish) (?:this|these|any|it|them|that|more|your)|need (?:these|your)"
    r"|(?:want|wish) to (?:receive|hear|be (?:contacted|texted|messaged|called|bothered|on)|get (?:any|these|your|texts|messages))) "
    r"| no (?:(?:los|las|lo|me) )?(?:quiero|deseo) (?:mas|nada|sus|su|esto|estos|estas|saber|recibir) "
    r"| no (?:los|las|lo) (?:quiero|deseo) "
    # "it has to end", "I want this to end".
    r"| (?:this|these|it|texts|messages) (?:has|have|needs|need|gotta|got|must) to end | want (?:this|these|it|them) to end "
    # declines and dismissals.
    r"| thank(?:s| you) but no | (?:i|we) (?:will|gonna) pass (?!(?:the|this|it|that|by|on|along|your|my) )"
    r"| (?:went|going|go) (?:with (?:another|someone|a different)|elsewhere) | not my (?:thing|cup) | get a life "
    r"| stay away from (?:me|us|my) | respect my privacy | answer is no "
    # wanting out, and ending the talk.
    r"| want out (?!of town )| (?:get|take) me out of (?:this|these|your) | take (?:this|my|the) number out "
    r"| (?:quiero|deseo) salir de (?:esto|esta|su) | (?:we are|were|we re) done here "
    r"| conversation (?:is )?over (?!(?:the|a|zoom|text|email|coffee|lunch|dinner) )| end of (?:discussion|conversation) | give it a rest |"
    r"(?<! i) f (?:u|you) | (?:not|dont|never) include me "
    r"| save your (?:time|breath) | no use for (?:you|your|this|these|it) |"
    r" not buying (?!(?:a|an|the|another|new|one|it) )| number (?:now )?belongs to | not the person (?:you|u) ")


def _signal(flat):
    text = " ".join(re.findall(r"[a-z0-9']+", flat))
    text = re.sub(r"(?<=[a-z])0|0(?=[a-z])", "o", text)  # "st0p"
    text = re.sub(r"(?<![a-z0-9'])(?:[a-z] ){2,}[a-z](?![a-z0-9'])", lambda m: m[0].replace(" ", ""), text)  # "s t o p"
    for pattern, word in _SPELLING:
        text = pattern.sub(word, text)
    words = text.split()
    negated = any(w in _NO_WORDS or w.endswith("n't") for w in words)
    joined = f" {' '.join(words).replace(chr(39), '')} "
    return (any(w.startswith(_SIGNAL_STARTS) or w in _SIGNAL_WORDS for w in words)
            or negated and any(w.startswith(_CONTACT_STARTS) for w in words)
            or negated and len(words) <= 8 and not _WANT_WORDS.isdisjoint(words)
            or any(pair in joined for pair in _PAIRS)
            or negated and any(f" {pair} " in joined for pair in ("me interesa", "hear from", "to hear", "to receive", "in touch"))
            or any(all(not group.isdisjoint(joined.split()) for group in groups) for groups in _TOGETHER)
            or joined.strip() in ("dont", "please dont", "seriously", "ugh", "smh", "bruh", "beat it", "jog on", "salir")
            or _REFUSED.search(joined) is not None
            or not _STOP_SIGNS.isdisjoint(flat)
            or len(short := _NOISE.sub(" ", text).split()) <= 6 and not _SHORT_WORDS.isdisjoint(short)
            or any(c.isalpha() and not "a" <= c <= "z" for c in flat))  # a script the rule cannot read


# Punctuation and brackets; not emoji, which say something on their own.
_MARK = r"[!-/:-@\[-\x60{-~\u00a1\u00ab\u00b7\u00bb\u00bf\u2010-\u205e]"


# Not knowing a way of saying stop is the normal case. So a text is answered only when it is known to be
# ordinary: nothing above flags it and every word in it is in harmless-words.txt. A new wording, a typo,
# another language or an emoji is not there, and holds the contact. Add a word only from a held text a
# person released. A word in NEVER is never harmless, whatever the file says.
NEVER = frozenset((
    # no
    "no not never nope nah none nothing nobody neither nor without cannot dont cant wont didnt doesnt wouldnt "
    "shouldnt isnt aint arent wasnt werent havent hasnt hadnt couldnt "
    # going away
    "off out away alone over done leave leaves leaving left end ends ending ended quit quits quitting "
    # texting
    "text texts texted texting txt txts message messages messaged messaging msg msgs number numbers list lists listed "
    "call calls called calling contact contacts contacted contacting send sends sending sent "
    "who wrong "
    # Spanish
    "nunca jamas ni nada nadie tampoco sin fuera paz deja deje dejen dejar dejame solo sola fin terminar termine "
    "salir salgo quitar quita quiten mensaje mensajes texto textos textear numero numeros lista listas llamar llama "
    "llame llamen llamada llamadas contacto contactar contacten enviar envia envie envien manda mande manden mandar "
    "escribir escriba escriban quien quienes equivocado equivocada"
).split())
HARMLESS = frozenset(w for w in Path(__file__).with_name("harmless-words.txt").read_text(encoding="utf-8").split()
                     if w not in NEVER and not w.endswith("n't"))


def _tokens(flat):
    """Anything that is not punctuation counts as a word, so an emoji or another alphabet is one."""
    words = (w.strip("'") for w in re.findall(rf"[a-z']+|[0-9]+|(?:(?!{_MARK})[^ a-z0-9'])+", flat))
    return [w for w in words if w]


# A campaign's approved ad text ("adText") brings its own words and default goal wording, for that campaign
# only. Never a no-word, a going-away word or a word about texting.
GOAL_PHRASES = ("find out",)  # "How can I find out if I qualify?"; "out" alone stays never-harmless
_NOT_OFFER = NEVER | _NO_WORDS | _SHORT_WORDS | _SIGNAL_WORDS | frozenset(
    "go goes going gone close closed closing finish finished finishing reply replies replying respond responding "
    "email emails skip skips skipping drop drops dropped dropping exit exits pause paused hold trash waste wasted "
    "wasting pest pests".split())


def _offer_word(word):
    return (word.isascii() and word.replace("'", "").isalpha() and word not in _NOT_OFFER
            and not word.endswith("n't") and not word.startswith(_SIGNAL_STARTS + _CONTACT_STARTS))


# An ad's own word counts only inside the ad's own phrase ("junk removal"), so an offer name cannot open a
# dismissal made from one of its words ("kick me", "take a hike"). No word list would know every offer.
_GLUE = frozenset("a an and at for in my of on or our the to with your".split())


def _neighbours(text):
    words = [w for w in _tokens(text) if w not in _GLUE]
    return list(zip(words, words[1:]))


def _known(flat, ad):
    """At least one word, and every one a number, a harmless word or one from a phrase of the approved ad text."""
    ad = _clean(ad)[1]
    phrases = set(_neighbours(ad))
    own = {w for pair in _neighbours(flat) if pair in phrases for w in pair if _offer_word(w)}
    for phrase in GOAL_PHRASES:
        edged = rf"(?<![a-z']){phrase}(?![a-z'])"
        if re.search(edged, ad):
            flat = re.sub(edged, " ", flat)
    words = _tokens(flat)
    return bool(words) and all(w.isascii() and w.isdigit() or w in HARMLESS or w in own for w in words)


# A line or sentence ends at a break, or at . ! ? ; before a space: not inside a price or a web address, and not
# after an abbreviation or an initial.
_ABBREVIATED = "".join(rf"(?<!(?<![^\W_]){word}\.)" for word in
                       "mr mrs ms dr dra lic st ave apt blvd rd sr jr sra srta vs etc approx [a-hj-z]".split())
_BOUNDARY = re.compile(rf"[\r\n\u2028\u2029]+|(?<=[.!?;]){_ABBREVIATED}[ \t\xa0]+", re.IGNORECASE)
_STRICTEST = ("stop", "asked", "unsure", "ordinary")


def verdict(body, known=True, ad=""):
    """"stop" is recorded; "asked" and "unsure" hold the contact; "ordinary" is answered.

    The whole text is judged, and each line and sentence on its own; the strictest answer wins.
    A sentence alone records a stop only where main's own rule records the whole text.
    `known` also holds any text with a word that is not harmless, or in the campaign's approved `ad` text."""
    whole = _judge(body, known, ad)
    parts = _BOUNDARY.split(body)
    if len(parts) == 1:
        return whole
    # The whole text holds every word, so a part is not asked for known words again (":)" alone has none).
    worst = min((_judge(part, False) for part in parts if part.strip()), key=_STRICTEST.index, default=whole)
    if worst == "stop" and not MAIN.match(body):
        worst = "asked"
    return min(whole, worst, key=_STRICTEST.index)


def _judge(body, known, ad=""):
    wide, flat = STOP.match(body), _clean(body)[1]
    if wide:
        return "stop" if MAIN.match(body) or _ALONE.fullmatch(_bare(flat)) else "asked"
    return "unsure" if MAIN.match(body) or _signal(flat) or known and not _known(flat, ad) else "ordinary"


# The receiver's own hold. It outlives restarts; only a person clears it (see the command below).
def _holder(location, contact):
    return digest(["opt-out", location, contact])


def _sourced(db):
    return any(row[1] == "source" for row in db.execute("PRAGMA table_info(opt_out)"))


def record_opt_out(db, location, contact, source="person"):
    """`source` is "customer" for a stop the contact texted, "person" for a person's explicit stop, or "flag"
    for a record made only from the provider's Do Not Disturb or opt-out flag.

    A person's explicit stop overwrites to "person"; nothing else replaces a stored source, so the flag our
    own block turns on never takes a customer's stop away from them. With nothing stored, a flag is "person".
    """
    if source not in ("customer", "person", "flag"):
        raise ValueError("unknown stop source")
    db.execute("CREATE TABLE IF NOT EXISTS opt_out(contact TEXT PRIMARY KEY, at INTEGER NOT NULL, source TEXT)")
    if not _sourced(db):
        db.execute("ALTER TABLE opt_out ADD COLUMN source TEXT")
    db.execute("INSERT INTO opt_out(contact,at,source) VALUES(?,?,?) ON CONFLICT(contact) DO "
               + ("UPDATE SET source='person'" if source == "person" else "NOTHING"),
               (_holder(location, contact), int(time.time()), "person" if source == "flag" else source))
    queue_stop(db, location, contact)


def stop_source(db, location, contact):
    """"customer", "person", or None when the contact is not opted out."""
    if not opted_out(db, location, contact):
        return None
    if not _sourced(db):
        return "person"
    row = db.execute("SELECT source FROM opt_out WHERE contact=?", (_holder(location, contact),)).fetchone()
    return "customer" if row[0] == "customer" else "person"


def opted_out(db, location, contact):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='opt_out'").fetchone()
                and db.execute("SELECT 1 FROM opt_out WHERE contact=?", (_holder(location, contact),)).fetchone())


def clear_opt_out(db, location, contact):
    return bool(opted_out(db, location, contact)
                and db.execute("DELETE FROM opt_out WHERE contact=?", (_holder(location, contact),)).rowcount)


# A hold is not an opt-out: nothing sends to the contact, and it ends only when a person or START ends it.

CODE_LABEL = "Here's my priority code:"  # the line the ad puts before its code


def held_kind(body, routes):
    """The verdict on what the customer wrote. The ad's code is taken out, with the punctuation around it and
    the fixed label, and the rest is judged as if neither had been there. The code excuses nothing the
    customer wrote.

    The campaign the code names, or else the only one on the line, adds its approved ad text's words to the
    harmless ones. Exactly that text beside its code is held only if the opt-out rule itself reads it as a
    request, so the ad's own first text is never held."""
    codes = "|".join(re.escape(route["prefix"].removesuffix("-")) for route in routes if route.get("prefix"))
    if not codes:
        return verdict(body)
    code = rf"(?<![^\W_])(?:{codes})-[ABCDU]-[A-HJ-NP-Z2-9]{{10}}(?![^\W_])"
    gap = r"[ \t\r\n\xa0]"  # spelled out: Python and JavaScript disagree on \s
    around = rf"(?:(?<![^ \t\r\n\xa0]){_MARK}+{gap}+)*{_MARK}*{code}{_MARK}*(?:{gap}+{_MARK}+(?![^ \t\r\n\xa0]))*"
    named = {match.split("-")[0].upper() for match in re.findall(code, body, re.IGNORECASE)}
    rest, found = re.subn(around, " ", body, flags=re.IGNORECASE)
    if found:
        routes = [r for r in routes if str(r.get("prefix")).removesuffix("-").upper() in named]
    ad = routes[0].get("adText") if len(routes) == 1 else None
    ad = ad if isinstance(ad, str) else ""
    if not found:
        return verdict(rest, ad=ad)
    words = (word.replace("'", "['\u2018\u2019]?") for word in CODE_LABEL.rstrip(":").split())
    rest = re.sub(f"{gap}+".join(words) + f"(?:{gap}*:)?", " ", rest, flags=re.IGNORECASE)  # colon or not
    flat = _clean(rest)[1]
    if ad and _clean(ad)[1] == flat:
        kind = verdict(rest, known=False)
        return "ordinary" if kind == "unsure" else kind  # "Junk removal": the owner's own words
    return verdict(rest, known=bool(_tokens(flat)), ad=ad)


def resumes(body):
    return _clean(body)[1] in ("start", "unstop")


def _held_table(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='maybe_stop'").fetchone())


def record_hold(db, location, contact, kind, body):
    db.execute("CREATE TABLE IF NOT EXISTS maybe_stop(location TEXT, contact TEXT, kind TEXT, at INTEGER, "
               "text TEXT, PRIMARY KEY(location, contact))")
    db.execute("INSERT OR IGNORE INTO maybe_stop VALUES(?,?,?,?,?)",
               (location, contact, kind, int(time.time()), body[:160]))
    # Blocked in the CRM too, except an unclear text from somebody the bot never had: their SMS stays on.
    ours = kind != "unsure" or _claimed(db, location, contact)
    queue_stop(db, location, contact, "pending" if ours else "done")


# Contacts the bot has been given, so a stop from one of them is also told to the owner.
def note_claim(db, location, contact):
    db.execute("CREATE TABLE IF NOT EXISTS claimed(contact TEXT PRIMARY KEY)")
    db.execute("INSERT OR IGNORE INTO claimed VALUES(?)", (_holder(location, contact),))


def _claimed(db, location, contact):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='claimed'").fetchone()
                and db.execute("SELECT 1 FROM claimed WHERE contact=?", (_holder(location, contact),)).fetchone())


def screen(db, location, contact, kind, body, routes, source="customer"):
    """Record a stop, which queues the CRM switch, or hold the contact. The owner is told of every hold, and of a
    stop from a contact the bot owns."""
    if kind == "stop":
        record_opt_out(db, location, contact, source)
    else:
        record_hold(db, location, contact, kind, body)
    if kind != "stop" or _claimed(db, location, contact):  # receiver.initialize() made the table
        # With no route to name, the row waits: route_reports() shows it on whatever is live next.
        named = [(r["campaignId"], r["revision"]) for r in routes] or [("", 0)]
        db.executemany("INSERT OR REPLACE INTO inbound_issue VALUES(?,?,'stop-unclear',?)",
                       [(*route, int(time.time() * 1000)) for route in named])
        _notice_table(db)
        db.executemany("INSERT OR IGNORE INTO held_for VALUES(?,?)",
                       [(_holder(location, contact), campaign) for campaign, _ in named])


def held(db, location, contact):
    return bool(_held_table(db) and db.execute(
        "SELECT 1 FROM maybe_stop WHERE location=? AND contact=?", (location, contact)).fetchone())


def blocked(db, location, contact):
    return opted_out(db, location, contact) or held(db, location, contact)


def _unhold(db, location, contact):
    if not held(db, location, contact):
        return False
    db.execute("DELETE FROM maybe_stop WHERE location=? AND contact=?", (location, contact))
    return True


def _notice_table(db):
    db.execute("CREATE TABLE IF NOT EXISTS held_for(contact TEXT, campaign TEXT, PRIMARY KEY(contact, campaign))")


def _close_notice(db, location, contact):
    # The owner's notice of a campaign goes with the last person it was about.
    _notice_table(db)
    db.execute("DELETE FROM held_for WHERE contact=?", (_holder(location, contact),))
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='inbound_issue'").fetchone():
        db.execute("DELETE FROM inbound_issue WHERE reason='stop-unclear' "
                   "AND campaign NOT IN (SELECT campaign FROM held_for)")


def release(db, location, contact):
    held_now = _unhold(db, location, contact)
    cleared = clear_opt_out(db, location, contact)
    if cleared or held_now:
        _close_notice(db, location, contact)
    return cleared or held_now


def confirm_stop(db, location, contact):
    record_opt_out(db, location, contact, "person")
    _unhold(db, location, contact)
    _close_notice(db, location, contact)


# The stop still has to reach the CRM's own SMS switch (crm/dnd.py).
def _stop_table(db):
    db.execute("""CREATE TABLE IF NOT EXISTS stop_enforce(
        location TEXT NOT NULL, contact TEXT NOT NULL, state TEXT NOT NULL, tries INTEGER NOT NULL,
        due INTEGER NOT NULL, error TEXT, at INTEGER NOT NULL, PRIMARY KEY(location, contact))""")


def queue_stop(db, location, contact, state="pending"):
    _stop_table(db)
    # A repeated stop keeps a pending row's age; anything else starts over. A 'done' row asks the CRM for nothing.
    db.execute("""INSERT INTO stop_enforce VALUES(?,?,?,0,0,NULL,?)
                  ON CONFLICT(location,contact) DO UPDATE SET state=excluded.state,tries=min(tries,1),due=0,error=NULL,at=excluded.at
                  WHERE state!='pending'""", (location, contact, state, int(time.time())))


def release_stop(db, location, contact, sent_at, start):
    """Queue the release for a START newer than the stop. The hold stays until the CRM switch reads off."""
    _stop_table(db)
    if not db.execute("""UPDATE stop_enforce SET state='release',tries=min(tries,1),due=0,error=NULL
                         WHERE location=? AND contact=? AND state!='release' AND at<=?""",
                      (location, contact, sent_at)).rowcount:
        return False
    start_note(db, location, contact, start)
    return True


def start_note(db, location, contact, data=None):
    """What Command Center needs to hear about a START: write it, or read it back."""
    db.execute("CREATE TABLE IF NOT EXISTS start_note(contact TEXT PRIMARY KEY, data TEXT NOT NULL)")
    holder = _holder(location, contact)
    if data is not None:
        db.execute("INSERT OR REPLACE INTO start_note VALUES(?,?)", (holder, json.dumps(data)))
    return json.loads(db.execute("SELECT data FROM start_note WHERE contact=?", (holder,)).fetchone()[0])


def owner_release(db, location, contact, connect):
    """The owner's way back in: our CRM switch off first, then the hold."""
    from . import dnd
    _stop_table(db)
    # A stop the CRM was never asked about has no switch to undo.
    db.execute("DELETE FROM stop_enforce WHERE location=? AND contact=? AND tries=0", (location, contact))
    switch = ""
    # An 'optin' row has its switch off already; only Command Center is still to be told.
    if db.execute("SELECT 1 FROM stop_enforce WHERE location=? AND contact=? AND state!='optin'",
                  (location, contact)).fetchone():
        try:
            done = dnd.release(connect(location), contact)
        except Exception as error:
            return f"NOT cleared: the CRM switch could not be turned off ({getattr(error, 'status', '') or type(error).__name__}); the hold stays"
        db.execute("DELETE FROM stop_enforce WHERE location=? AND contact=?", (location, contact))
        switch = "; " + {"released": "CRM switch turned off", "already-off": "CRM switch was already off",
                         "left-on": "CRM switch LEFT ON: it was not set by this system, or it is permanent"}[done]
    return ("cleared" if release(db, location, contact) else "no hold for that contact") + switch


def stop_overdue(db, location, now):
    _stop_table(db)
    return bool(db.execute("SELECT 1 FROM stop_enforce WHERE location=? AND state='pending' AND at<?",
                           (location, int(now) - 60)).fetchone())


OWNERS = {"none", "human", "native_ghl", "openclaw", "other-bot", "suppressed", "crm_sender_pro"}
DELIVERY_KIND = "inbound-sms-destination"
# "Came in through the texting app in this account": a name, never a number.
APP_KIND = "inbound-app-account"
APP_KEYS = frozenset(("kind", "channel", "direction", "evidenceRef", "observedAtMs", "dateAdded", "locationId",
                      "messageId", "conversationId", "contactId", "conversationProviderId", "from",
                      "recipientLabel"))
DELIVERY_CHANNEL = "SMS"


class MissingDeliveryReadback(InstallationBlocked):
    """The independent per-message destination proof was not supplied."""


class OutsideWindow(InstallationBlocked):
    """An ordinary text past the two-minute claim window."""


def stop_event(webhook, record=None, permission=None, routes=()):
    """A STOP or a CRM opt-out record. It has no age limit: it is handed on however late.

    A held text ("asked", "unsure") is not one: it must never be recorded as a permanent stop."""
    return (held_kind(str(webhook.get("body") or ""), routes) == "stop" or webhook.get("status") == "opt_out"
            or isinstance(record, dict) and record.get("status") == "opt_out"
            or isinstance(permission, dict) and permission.get("smsOptOut") is True)


def labeled_recipient(value):
    """An opaque recipient label has letters but no phone digits or plus sign."""
    return (isinstance(value, str) and value == value.strip() and 0 < len(value) < 256
            and value.isprintable() and any(c.isalpha() for c in value)
            and not any(c.isnumeric() or c == "+" for c in value))


def _conflict(condition, message):
    # Match provider_feed.require: invalid evidence is a ValueError. A missing
    # delivery readback is a MissingDeliveryReadback so the receiver records a
    # delivery_readback_missing issue for the operator.
    if not condition:
        raise ValueError(message)


def _field(value, description):
    if not isinstance(value, str) or not 0 < len(value) < 256 or any(ord(c) < 32 for c in value):
        raise InstallationBlocked(f"Missing verified {description}")
    return value


def _timestamp(value):
    if not isinstance(value, str):
        raise InstallationBlocked("Convert and Flow Go High Level message timestamp is missing")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError
        return int(parsed.timestamp() * 1000)
    except (ValueError, OverflowError, OSError):
        raise InstallationBlocked("Convert and Flow Go High Level message timestamp is invalid") from None


def _fresh(record, label, now, message_at):
    if not isinstance(record, dict):
        raise InstallationBlocked(f"Trusted {label} readback is missing")
    _field(record.get("evidenceRef"), f"{label} evidence reference")
    observed = record.get("observedAtMs")
    if type(observed) is not int or not now - 120_000 <= observed <= now + 5_000 or observed < message_at - 5_000:
        raise InstallationBlocked(f"Trusted {label} provider readback is stale")
    return record


def _delivery(original, target, labels, observed, now, at):
    """Validate a fresh per-message inbound-sms-destination observation."""
    if observed.get("delivery") is None:
        raise MissingDeliveryReadback("Independent inbound delivery readback is missing")
    delivery = _fresh(observed.get("delivery"), "SMS delivery", now, at)
    app = delivery.get("kind") == APP_KIND
    _conflict(app or delivery.get("kind") == DELIVERY_KIND,
              "Inbound delivery readback has an unexpected kind")
    _conflict(delivery.get("channel") == DELIVERY_CHANNEL,
              "Inbound delivery readback does not name the SMS channel")
    _conflict(delivery.get("direction") == "inbound",
              "Inbound delivery readback is not for an inbound message")
    if app:
        record = (observed.get("message") or {}).get("record") or {}
        provider = delivery.get("conversationProviderId")
        _conflict(set(delivery) == APP_KEYS and isinstance(provider, str) and provider.strip() != ""
                  and delivery["recipientLabel"] == original.get("to") == record.get("to"),
                  "Texting app delivery readback is incomplete or names a different recipient")
    else:
        _conflict(delivery.get("to") == target and isinstance(target, str) and E164.fullmatch(target),
                  "Inbound delivery readback does not verify the configured receiving number")
    _conflict(delivery.get("recipientLabel") in labels
              and labeled_recipient(delivery.get("recipientLabel")),
              "Inbound delivery readback does not bind the callback recipient label")
    line, message = observed.get("line"), observed.get("message")
    _conflict(isinstance(line, dict) and isinstance(message, dict),
              "Independent message and line readback is missing")
    _conflict(delivery.get("evidenceRef") != line.get("evidenceRef")
              and delivery.get("evidenceRef") != message.get("evidenceRef"),
              "Inbound delivery readback is not a separate observation")
    _conflict(abs(_timestamp(delivery.get("dateAdded")) - at) <= 1000,
              "Inbound delivery readback is for a different message time")
    for key in ("locationId", "messageId", "conversationId", "contactId", "from", "conversationProviderId"):
        _conflict(delivery.get(key) == original.get(key),
                  "Inbound delivery readback belongs to a different message")
    return delivery


def confirm_delivery(original, candidate, observed, route, *, now_ms=None):
    """Resolve an opaque recipient label only from a fresh per-message destination receipt.

    The signed callback's recipient may be an opaque label. The lookup event
    (candidate) carries only the approved route's configured E.164 as a lookup
    hint. It becomes a destination only when a fresh independent
    inbound-sms-destination observation names the exact channel, location,
    contact, message, conversation and provider, and confirms the E.164 line.
    Send From, a label, a suffix, an outbound delivery or a configured number
    alone can never resolve the recipient.
    """
    now = int(time.time() * 1000) if now_ms is None else now_ms
    message = observed.get("message") if isinstance(observed, dict) else None
    record = message.get("record") if isinstance(message, dict) else None
    if (not isinstance(record, dict) or not isinstance(candidate, dict)
            or not isinstance(original, dict)):
        raise InstallationBlocked("Independent inbound message readback is missing")
    target = candidate.get("to")
    # HighLevel signs a texting app's text as "Custom" with no `to` and no `from` (null, "" or {}); the record names both.
    if original.get("messageType") == "Custom" and (observed.get("delivery") or {}).get("kind") == APP_KIND:
        original = {**original, **{key: record.get(key) for key in ("to", "from")
                                   if original.get(key) in (None, "", {})}}
    parties = (original.get("to"), record.get("to"))
    if parties == (target, target):
        return observed
    if not (isinstance(route, dict) and route.get("messageRead") == "managed"
            and target == route.get("number") and isinstance(target, str)
            and E164.fullmatch(target) and sms_kind(record, webhook=False) == 20
            and sms_kind(original, webhook=True) in (20, "SMS")):
        raise InstallationBlocked("An opaque recipient label requires a managed per-message destination binding")
    labels = {value for value in parties if value != target}
    if len(labels) != 1 or not labeled_recipient(next(iter(labels))):
        raise InstallationBlocked("The inbound recipient label is missing or conflicts with the message record")
    _delivery(original, target, labels, observed, now, _timestamp(original.get("dateAdded")))
    return {**observed, "message": {**message, "record": {**record, "to": target}}}


def sms_kind(record, *, webhook):
    """Accept exact SMS labels only. A generic SMS webhook can have either subtype."""
    label = record.get("messageType")
    # "Custom" is a signed copy's label only; the CRM records must still say kind 20 themselves.
    if label not in ("SMS", "TYPE_SMS", "CUSTOM_SMS", "TYPE_CUSTOM_SMS") and not (webhook and label == "Custom"):
        return None
    subtype = {"TYPE_SMS": 2, "CUSTOM_SMS": 20, "TYPE_CUSTOM_SMS": 20, "Custom": 20}.get(label)
    if record.get("messageTypeString") is not None:
        name = record["messageTypeString"]
        if name not in ("TYPE_SMS", "TYPE_CUSTOM_SMS"):
            raise InstallationBlocked("Convert and Flow Go High Level SMS has conflicting channel types")
        code = 2 if name == "TYPE_SMS" else 20
        if subtype is not None and subtype != code:
            raise InstallationBlocked("Convert and Flow Go High Level SMS has conflicting channel types")
        subtype = code
    for key in (("messageTypeId",) if webhook else ("messageTypeId", "type")):
        # Only the optional messageTypeId may be null; a present primary readback type must stay an int.
        if key == "messageTypeId" and record.get(key) is None:
            continue
        if key not in record:
            continue
        code = record[key]
        if type(code) is not int or code not in (2, 20) or subtype not in (None, code):
            raise InstallationBlocked("Convert and Flow Go High Level SMS has conflicting numeric channel")
        subtype = code
    if subtype == 20 and not _field(record.get("conversationProviderId"), "SMS provider").strip():
        raise InstallationBlocked("Convert and Flow Go High Level custom SMS has no provider identifier")
    return subtype if subtype is not None else ("SMS" if webhook else 2)


def inbound_sms_event(event):
    return (event.get("type") == "InboundMessage" and event.get("direction") == "inbound"
            and sms_kind(event, webhook=True) is not None)


def highlevel_sms(job, webhook, capture, *, now_ms=None):
    """Map source-authenticated provider records. This function performs no I/O.

    The caller verifies the source HMAC. The source itself verifies the
    HighLevel webhook and fetches fresh readback with independent credentials.
    A different direction, channel or receiving line is an ignore decision.
    """
    now = int(time.time() * 1000) if now_ms is None else now_ms
    if (not isinstance(webhook, dict) or not isinstance(capture, dict)
            or capture.get("schema") != "ats.ghl.inbound-readback.v1"
            or capture.get("providerWebhookVerified") is not True):
        raise InstallationBlocked("Convert and Flow Go High Level callback authentication evidence is missing")
    location = _field(job.get("locationId"), "CRM location")
    number = _field(job.get("number"), "receiving number")
    if not E164.fullmatch(number) or type(job.get("pilot")) is not bool:
        raise InstallationBlocked("Campaign SMS channel scope is incomplete")
    if webhook.get("locationId") != location:
        raise InstallationBlocked("Convert and Flow Go High Level callback belongs to a different location")
    if not inbound_sms_event(webhook):
        return None
    to = _field(webhook.get("to"), "Convert and Flow Go High Level receiving number")
    sender = _field(webhook.get("from"), "Convert and Flow Go High Level sender")
    if not E164.fullmatch(to) or not E164.fullmatch(sender):
        raise InstallationBlocked("Convert and Flow Go High Level SMS numbers must be verified E.164")
    if to != number:
        return None
    # Managed snapshot reads also enforce the signed roster. Neither an
    # external snapshot nor a matching prefix can choose a different line.
    from .registered_lines import registered_number
    registered_number(location, to, pilot=job["pilot"])
    contact = _field(webhook.get("contactId"), "contact")
    conversation = _field(webhook.get("conversationId"), "conversation")
    message = _field(webhook.get("messageId"), "message")
    body = webhook.get("body", "")
    if not isinstance(body, str) or len(body) >= 16_000:
        raise InstallationBlocked("Convert and Flow Go High Level message body violates the scope limit")
    at = _timestamp(webhook.get("dateAdded"))
    late = "Convert and Flow Go High Level inbound SMS is outside the live claim window"
    if at > now + 5_000:
        raise InstallationBlocked(late)

    _field(capture.get("webhookEvidenceRef"), "authenticated webhook reference")
    native_message = _fresh(capture.get("message"), "message", now, at).get("record")
    if (not isinstance(native_message, dict) or native_message.get("id") != message
            or native_message.get("contactId") != contact or native_message.get("conversationId") != conversation
            or native_message.get("locationId") != location or sms_kind(native_message, webhook=False) is None
            or native_message.get("direction") != "inbound" or native_message.get("to") != to
            or native_message.get("from") != sender or native_message.get("body", "") != body
            or abs(_timestamp(native_message.get("dateAdded")) - at) > 1000):
        raise InstallationBlocked("Convert and Flow Go High Level message readback differs from the verified inbound callback")
    if sms_kind(webhook, webhook=True) not in ("SMS", sms_kind(native_message, webhook=False)):
        raise InstallationBlocked("Convert and Flow Go High Level SMS subtype differs from the verified callback")
    if webhook.get("conversationProviderId") != native_message.get("conversationProviderId"):
        raise InstallationBlocked("Convert and Flow Go High Level conversation delivery provider does not match readback")

    line = _fresh(capture.get("line"), "receiving line", now, at)
    if (line.get("locationId") != location or line.get("phoneNumber") != number
            or line.get("active") is not True or line.get("smsCapable") is not True):
        raise InstallationBlocked("Provider cannot confirm the active campaign SMS line")
    contact_read = _fresh(capture.get("contact"), "contact", now, at)
    if (contact_read.get("locationId") != location or contact_read.get("contactId") != contact
            or contact_read.get("verifiedSender") != sender):
        raise InstallationBlocked("Provider contact readback does not bind the verified sender")
    permission = _fresh(capture.get("permission"), "messaging permission", now, at)
    ownership = _fresh(capture.get("ownership"), "conversation ownership", now, at)
    for record in (permission, ownership):
        if (record.get("locationId") != location or record.get("contactId") != contact
                or record.get("conversationId") != conversation or record.get("receivingNumber") != to):
            raise InstallationBlocked("Provider permissions or ownership belong to another conversation")
    flags = ("replyPermitted", "globalDnd", "smsDnd", "locationSuppressed", "smsOptOut")
    if any(type(permission.get(key)) is not bool for key in flags):
        raise InstallationBlocked("Verified provider SMS permission or suppression is unknown")
    owner = ownership.get("owner")
    if not isinstance(owner, str) or owner not in OWNERS:
        raise InstallationBlocked("Verified provider conversation ownership is unknown")

    # "asked" and "unsure" get no reply and record nothing; the receiver holds the contact.
    kind = held_kind(body, [job])
    optout = stop_event(webhook, native_message, permission, [job])
    if not optout and at < now - 120_000:
        raise OutsideWindow(late)
    suppressed = (permission["globalDnd"] or permission["smsDnd"] or permission["locationSuppressed"]
                  or owner == "suppressed" or optout)
    if not suppressed and kind == "ordinary" and owner == "none" and ownership.get("activeAgentId") is not None:
        raise InstallationBlocked("Inbound conversation ownership conflicts with an active agent")
    if not body and not suppressed:
        return None
    # A provider status opt-out can have an empty message body. Preserve its
    # suppression through the same signed transaction without substituting text.
    active_agent = ownership.get("activeAgentId") if owner == "native_ghl" else None
    if active_agent is not None:
        active_agent = _field(active_agent, "active conversation agent")
    return {**({"activeAgentId": active_agent} if active_agent is not None else {}),
            "locationId": location, "contactId": contact, "conversationId": conversation,
            "messageId": message, "atMs": at, "to": to, "body": body, "direction": "inbound", "channel": "SMS",
            "pilot": job["pilot"], "provider": job["provider"], "owner": owner,
            "replyPermitted": permission["replyPermitted"] and not suppressed and kind == "ordinary",
            "suppressed": suppressed, "optOut": optout}


def main(argv):
    if argv == ["--verdict"]:  # one text per line in, one answer per line out
        for line in sys.stdin:
            print(verdict(line.rstrip("\n")))
        return
    # The rest is for a person, in the receiver's environment:
    # python3 -m crm.inbound --held | CONTACT_ID | CONTACT_ID --stop
    from contextlib import closing
    from provider_feed import database
    location = os.environ["AD_TO_TEXT_LOCATION_ID"]
    with closing(database()) as db, db:
        if argv == ["--held"]:
            rows = db.execute("SELECT contact,kind,at,text FROM maybe_stop WHERE location=? ORDER BY at",
                              (location,)).fetchall() if _held_table(db) else []
            for contact, kind, at, text in rows:
                shown = re.sub(r"\+?\d(?:[\s().-]*\d){6,}", "[number]", " ".join(text.split()))
                print(contact, kind, time.strftime("%b %d %I:%M %p", time.localtime(at)), shown, sep=" | ")
            if not rows:
                print("nobody is held")
        elif len(argv) == 2 and argv[1] == "--stop":
            confirm_stop(db, location, argv[0])
            print("recorded as opted out")
        else:
            if len(argv) != 1 or argv[0].startswith("-"):
                raise SystemExit("usage: python3 -m crm.inbound --held | CONTACT_ID [--stop] | --verdict")
            from .highlevel import HighLevel
            print(owner_release(db, location, argv[0], HighLevel))


if __name__ == "__main__":
    main(sys.argv[1:])
