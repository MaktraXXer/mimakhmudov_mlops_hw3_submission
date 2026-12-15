FROM python:3.12.12-slim-bookworm
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
COPY agent_api/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt
COPY agent_api /app/agent_api
COPY config /app/config
COPY sql/003_knowledge.sql /app/sql/003_knowledge.sql
COPY sql/004_agent.sql /app/sql/004_agent.sql
COPY sql/005_memory.sql /app/sql/005_memory.sql
COPY data/knowledge.jsonl /app/data/knowledge.jsonl
COPY data/service_state.json /app/data/service_state.json
CMD ["uvicorn", "agent_api.main:app", "--host", "0.0.0.0", "--port", "8000"]
