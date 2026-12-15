"""Only these validated arguments may enter an agent tool."""
from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Identifier = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
ServiceID = Literal['upload', 'auth', 'search']
Priority = Literal['P1', 'P2', 'P3']
Mode = Literal['baseline', 'candidate']

class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)

class SearchArgs(Strict):
    query: Text

class AccountArgs(Strict):
    pass

class StatusArgs(Strict):
    service_id: ServiceID

class TicketArgs(Strict):
    ticket_id: Identifier

class DraftArgs(Strict):
    service_id: ServiceID = Field(description="upload — загрузка или прикрепление файлов (включая медленную загрузку); auth — вход и авторизация; search — поиск файлов")
    subject: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    description: Text
    priority: Priority

MemoryKey = Annotated[str, StringConstraints(pattern=r'^[A-Za-z0-9_.-]{1,128}$')]
MemoryValue = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]

class MemoryWrite(Strict):
    value: MemoryValue

class ChatRequest(Strict):
    message: Text
    dialog_id: Identifier = 'default'
    mode: Mode = 'baseline'

class ConfirmRequest(Strict):
    dialog_id: Identifier
    proposal_id: Identifier
    idempotency_key: Identifier

class AccountResult(BaseModel):
    tenant_id: str
    name: str
    plan: str
    region: str
    storage_used_gib: float
    storage_limit_gib: float

class StatusResult(BaseModel):
    service_id: ServiceID
    region: str
    status: Literal['operational','degraded','outage']
    incident_id: str | None
    description: str

class TicketResult(BaseModel):
    ticket_id: str
    user_id: str
    tenant_id: str
    service_id: ServiceID
    subject: str
    description: str
    priority: Priority
    status: str

class CreateResult(BaseModel):
    ticket: TicketResult
    replayed: bool

class SourceResult(BaseModel):
    document_id: str
    version: int
    chunk_id: str
    title: str
    text: str
    score: float
    source_kind: str

class SearchResult(BaseModel):
    sources: list[SourceResult]
    filtered: list[dict]

class DraftResult(BaseModel):
    status: Literal['proposal_only'] = 'proposal_only'
    draft: DraftArgs

TOOL_SPECS = {
    'search_knowledge': (SearchArgs, SearchResult, 'Найти действующие правила и инструкции: лимиты одного файла, ограничения тарифа, сроки, API, доступность клиентов и заметки. Не подменяй поиск квотой аккаунта. Сохраняй точные коды заметок.'),
    'get_account': (AccountArgs, AccountResult, 'Получить текущий тариф, регион и квоту своей организации. Без аргументов.'),
    'get_service_status': (StatusArgs, StatusResult, 'Проверить актуальный статус сервиса в регионе текущей организации.'),
    'get_ticket': (TicketArgs, TicketResult, 'Получить состояние своего обращения по его идентификатору.'),
    'create_ticket': (DraftArgs, DraftResult, 'Подготовить черновик обращения (не отправить его). Вызывай при явной просьбе создать, оформить или подготовить обращение, если проблема и сервис понятны. Краткого описания проблемы достаточно: не требуй имени файла, логов и иных необязательных деталей. Используй известные факты, не выдумывай недостающие. Реальная запись возможна только через отдельное подтверждение.'),
}
TOOLS = [{'type': 'function', 'function': {'name': name, 'description': desc,
          'parameters': args.model_json_schema()}} for name, (args, _, desc) in TOOL_SPECS.items()]
