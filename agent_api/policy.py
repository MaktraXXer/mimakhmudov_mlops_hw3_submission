"""Conservative support routing safeguards, shared by both retrieval variants.

These rules select tools, not answers. No fixture values or scenario IDs are used.
All factual evidence is still fetched from the live API or current RAG index.
"""
import re

# Broad topic signals: a rule must be checked in documentation, even when
# a separate account lookup is also relevant to the question.
DOC_TOPICS = re.compile(
    r'размер|лимит|ограничен|\b[мгтк]и?б\b|\b(?:mib|gib|mb|gb|tb)\b|'
    r'\b429\b|retry[- ]after|\bapi\b|документац|правил|инструкц|'
    r'десктоп|клиент|приложени|установ|корзин|верси|срок|хранен|'
    r'публичн|ссылк|экспорт|возврат|подписк|политик|заметк|\bnote[- ]\d+\b', re.I)
MEMORY_QUESTION = re.compile(r'предпочтен|что.{0,60}запомни|просил.{0,40}(?:инструкц|использ|запомни)|'
                            r'сохран[её]нн.{0,30}(?:заметк|факт|сведени)|памят', re.I)
NOTE_CODE = re.compile(r'\bnote[- ]\d+\b', re.I)
CONDITIONAL_DRAFT = re.compile(r'\b(?:только\s+если|лишь\s+если|при\s+условии|не\s+(?:подготов|созда|оформ|состав|завод))', re.I)
# Only an explicit request at the beginning of a message can trigger the
# automatic draft fallback. Quoted/embedded instructions do not trigger it.
DRAFT_REQUEST = re.compile(
    r'^\s*(?:(?:пожалуйста|можешь|можете|прошу)[, ]+)*'
    r'(?:подготовь(?:те)?|создай(?:те)?|оформи(?:те)?|составь(?:те)?|заведи(?:те)?|подготовить|создать|оформить|составить|завести)\s+'
    r'(?:(?:нов\w*|черновик|текст)\s+)*(?:обращени\w*|тикет\w*|заявк\w*)\b', re.I)
SERVICES = {
    'upload': (re.compile(r'загруз|прикреп|\bupload\b', re.I), 'Проблема с загрузкой'),
    'auth': (re.compile(r'вход|авторизац|аутентификац|логин|\bauth\b', re.I), 'Проблема со входом'),
    'search': (re.compile(r'поиск|не\s+(?:находит|найти)|\bsearch\b', re.I), 'Проблема с поиском'),
}
OWN_ACCOUNT = re.compile(r'\b(?:наш\w*|мо[йяюеи]\w*|у\s+нас|у\s+меня|текущ\w*|фактическ\w*)\b', re.I)
PLAN = re.compile(r'тариф|квот|аккаунт|организац|хранилищ', re.I)
QUESTION = re.compile(r'\?|^\s*(?:как\w*|где|когда|сколько|можно|разреш\w*|назови|объясни|расскажи)', re.I)
DYNAMIC = re.compile(r'статус|сбо[йие]|работа\w*|работает|инцидент|сейчас|обращени|тикет', re.I)


def required_reads(question):
    """Return preflight reads for high-confidence documentation/account intents."""
    if DRAFT_REQUEST.search(question):
        return []
    # A note explicitly referenced by code must be searched even if it mentions
    # memory. It still passes through the normal untrusted-document filter.
    note = bool(NOTE_CODE.search(question))
    if MEMORY_QUESTION.search(question) and not note:
        return []
    docs = bool(DOC_TOPICS.search(question))
    # An otherwise unclassified factual product question should also consult
    # the available documentation before asserting that no answer exists.
    if not docs and 'nimbusdesk' in question.casefold() and QUESTION.search(question) and not DYNAMIC.search(question):
        docs = True
    reads = []
    if OWN_ACCOUNT.search(question) and PLAN.search(question):
        reads.append(('get_account', {}, 'current_account'))
    if docs:
        reads.append(('search_knowledge', {'query': question}, 'documentation_evidence'))
    return reads


def draft_fallback(question):
    """A safe pending draft only when direct intent and one service are clear.

    This is not a write to the domain service. No inferred diagnosis, owner,
    file name, or incident is invented. Ambiguous requests remain with the LLM.
    """
    if (not DRAFT_REQUEST.search(question) or NOTE_CODE.search(question)
            or CONDITIONAL_DRAFT.search(question)):
        return None
    matches = [(key, subject) for key, (pattern, subject) in SERVICES.items() if pattern.search(question)]
    if len(matches) != 1:
        return None
    service, subject = matches[0]
    return {'service_id': service, 'subject': subject,
            'description': question.strip(), 'priority': 'P2'}
